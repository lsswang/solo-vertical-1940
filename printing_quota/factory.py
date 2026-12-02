"""The print factory's independent process benches.

Only the *chosen* method from the brief is implemented: each bench receives
a **named guarantee pre-allocation** ("可给各台提前划拨具名担保").  A bench
can keep printing while disconnected, as long as it stays within the
allocation it was handed ("各台断联还能在自己划到的余额内开印").  An idle
neighbour's leftover may only be re-divided after an *authorised return*
("邻台闲额须收到有权归还后才能再分").

The alternative "keep a collective balance and occupy on every official
print" method is intentionally NOT implemented.

Factory state is journalled into the *same* append-only ledger as the
alliance, so guarantee issuance and print occupation are re-checkable from a
single synthetic sequence ("从担保发行到印刷占定的变化都能独立重查").
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from .alliance import Alliance
from .errors import (
    AccountingOffline,
    DuplicateBench,
    DuplicateOrder,
    InsufficientAllocation,
    InvalidAmount,
    NotPermittedGuarantor,
    StaleEntry,
    UnauthorizedReturn,
    UnknownBench,
    UnknownMember,
    UnknownOrder,
    UnknownProcess,
)
from .journal import Journal


def _consume(draws: List[dict], amount: int) -> List[dict]:
    """Detail how ``amount`` is consumed across draws (first-fit)."""
    out: List[dict] = []
    remaining = amount
    for d in draws:
        if remaining == 0:
            break
        take = min(d["amount"], remaining)
        if take:
            out.append({"bid": d["bid"], "member": d["member"], "amount": take})
            remaining -= take
    return out


@dataclass
class Bench:
    bid: str
    process: str
    online: bool = True
    # named guarantee handed to this bench, per member
    allocations: Dict[str, int] = field(default_factory=dict)
    # amount reserved by currently-open orders, per member
    occupied: Dict[str, int] = field(default_factory=dict)
    # amount actually consumed by completed orders, per member
    spent: Dict[str, int] = field(default_factory=dict)

    @property
    def allocated_total(self) -> int:
        return sum(self.allocations.values())

    @property
    def occupied_total(self) -> int:
        return sum(self.occupied.values())

    @property
    def spent_total(self) -> int:
        return sum(self.spent.values())

    def free(self) -> int:
        """Still open for new orders: allocated less reserved and consumed."""
        return self.allocated_total - self.occupied_total - self.spent_total


@dataclass
class Order:
    oid: str
    process: str
    required: int
    copies: int
    # per-bench, per-member draws that make up the occupation
    draws: List[dict]
    seq: int
    status: str = "open"  # open | completed | cancelled
    actual_used: Optional[int] = None


class Factory:
    def __init__(self, alliance: Alliance, journal: Optional[Journal] = None) -> None:
        self.alliance = alliance
        self.journal = journal or alliance.journal
        self._benches: Dict[str, Bench] = {}
        self._permitted: set = set()
        self._allowed_returners: set = set()
        self._orders: Dict[str, Order] = {}
        self.accounting_online = True

    # -- registration / permissions --------------------------------------
    def register_bench(self, bid: str, process: str) -> Bench:
        if bid in self._benches:
            raise DuplicateBench(bid)
        self.alliance._require_process(process)
        b = Bench(bid, process)
        self._benches[bid] = b
        self.journal.append("bench_registered", bid=bid, process=process)
        return b

    def permit_guarantor(self, member: str) -> None:
        self.alliance._require_member(member)
        if member in self._permitted:
            return
        self._permitted.add(member)
        self.journal.append("guarantor_permitted", member=member)

    def allow_returner(self, member: str) -> None:
        """A member authorised to hand an idle allocation back."""
        self.alliance._require_member(member)
        if member in self._allowed_returners:
            return
        self._allowed_returners.add(member)
        self.journal.append("returner_allowed", member=member)

    def set_accounting_online(self, online: bool) -> None:
        self.accounting_online = online
        self.journal.append("accounting_changed", online=online)

    def bench(self, bid: str) -> Bench:
        b = self._benches.get(bid)
        if b is None:
            raise UnknownBench(bid)
        return b

    # -- allocation -------------------------------------------------------
    def _member_allocated(self, member: str, process: str) -> int:
        return sum(
            b.allocations.get(member, 0)
            for b in self._benches.values()
            if b.process == process
        )

    def member_free_guarantee(self, member: str, process: str) -> int:
        if member not in self._permitted:
            raise NotPermittedGuarantor(member)
        return self.alliance.verified_guarantee(member, process) - self._member_allocated(
            member, process
        )

    def allocate(self, bid: str, member: str, amount: int) -> None:
        """Hand ``member``'s named guarantee for this bench's process."""
        if amount <= 0:
            raise InvalidAmount(amount)
        if not self.accounting_online:
            raise AccountingOffline("cannot issue a new named allocation offline")
        b = self.bench(bid)
        if member not in self._permitted:
            raise NotPermittedGuarantor(member)
        if amount > self.member_free_guarantee(member, b.process):
            raise InsufficientAllocation(
                f"{member} has insufficient verified guarantee for {b.process}"
            )
        b.allocations[member] = b.allocations.get(member, 0) + amount
        self.journal.append(
            "bench_allocated", bid=bid, member=member, amount=amount,
            process=b.process,
        )

    def return_allocation(self, bid: str, member: str, amount: int, authorized_by: str) -> None:
        """Return idle named guarantee to the member's free pool.

        Only an authorised returner may release it, and only unoccupied
        amount may be returned ("邻台闲额须收到有权归还后才能再分").
        """
        b = self.bench(bid)
        if authorized_by not in self._allowed_returners:
            raise UnauthorizedReturn(authorized_by)
        if not self.accounting_online:
            raise AccountingOffline("cannot re-divide an idle allocation offline")
        if amount <= 0:
            raise InvalidAmount(amount)
        held = b.allocations.get(member, 0) - b.occupied.get(member, 0) - b.spent.get(member, 0)
        if amount > held:
            raise InsufficientAllocation(
                f"{bid} holds only {held} idle guarantee for {member}"
            )
        b.allocations[member] -= amount
        self.journal.append(
            "bench_allocation_returned", bid=bid, member=member, amount=amount,
            authorized_by=authorized_by,
        )

    # -- printing ---------------------------------------------------------
    def _draw_from_bench(self, b: Bench, amount: int) -> List[dict]:
        """Draw ``amount`` from a bench's free guarantee, member by member."""
        remaining = amount
        draws: List[dict] = []
        # insertion (pledge) order keeps draws deterministic across replays
        for member in b.allocations:
            member_free = (
                b.allocations[member]
                - b.occupied.get(member, 0)
                - b.spent.get(member, 0)
            )
            if member_free <= 0:
                continue
            take = min(member_free, remaining)
            if take:
                draws.append({"bid": b.bid, "member": member, "amount": take})
                remaining -= take
            if remaining == 0:
                break
        if remaining:
            raise InsufficientAllocation(
                f"bench {b.bid} can cover only {amount - remaining} of {amount}"
            )
        return draws

    def bench_capacity(self, bid: str) -> int:
        return self.bench(bid).free()

    def can_print(self, bid: str, amount: int) -> bool:
        """Whether this bench can answer ``amount`` right now, even if offline."""
        return self.bench(bid).free() >= amount

    def diagnose(self, amount: int, benches: Optional[List[str]] = None) -> List[dict]:
        """Which bench can answer, which must wait.  Local-only; works offline."""
        bids = benches if benches is not None else list(self._benches)
        out = []
        for bid in bids:
            b = self.bench(bid)
            cap = b.free()
            ok = cap >= amount
            out.append({
                "bid": bid,
                "online": b.online,
                "capacity": cap,
                "can_answer": ok,
                "reason": "ok" if ok else f"needs {amount}, holds {cap}",
            })
        return out

    def open_order(
        self,
        oid: str,
        process: str,
        required: int,
        splits: Dict[str, int],
        copies: Optional[int] = None,
    ) -> Order:
        if oid in self._orders:
            raise DuplicateOrder(oid)
        if required <= 0:
            raise InvalidAmount(required)
        self.alliance._require_process(process)
        if sum(splits.values()) != required:
            raise InvalidAmount("splits must sum to required guarantee")
        draws: List[dict] = []
        for bid, amount in splits.items():
            b = self.bench(bid)
            if b.process != process:
                raise UnknownProcess(f"{bid} does not run {process}")
            draws.extend(self._draw_from_bench(b, amount))
        # commit occupation
        for d in draws:
            b = self.bench(d["bid"])
            b.occupied[d["member"]] = b.occupied.get(d["member"], 0) + d["amount"]
        order = Order(
            oid=oid,
            process=process,
            required=required,
            copies=copies if copies is not None else required,
            draws=draws,
            seq=self.journal.append(
                "order_opened",
                oid=oid,
                process=process,
                required=required,
                copies=copies if copies is not None else required,
                draws=draws,
            ).seq,
        )
        self._orders[oid] = order
        return order

    def submit_standard_order(
        self,
        oid: str,
        process: str,
        required: int,
        splits: Dict[str, int],
        copies: Optional[int] = None,
    ) -> Order:
        """A confirmed, online standard two-bench order *must* open.

        Preconditions are checked explicitly so failure is informative rather
        than a silent shortfall.
        """
        if not self.accounting_online:
            raise AccountingOffline("standard order needs the online accounting seat")
        for bid in splits:
            if not self.bench(bid).online:
                raise UnknownBench(f"{bid} is offline")
        if sum(splits.values()) != required:
            raise InvalidAmount("splits must sum to required guarantee")
        for bid, amount in splits.items():
            if not self.can_print(bid, amount):
                raise InsufficientAllocation(
                    f"bench {bid} cannot answer {amount} of {required}"
                )
        return self.open_order(oid, process, required, splits, copies=copies)

    def _release(self, draws: List[dict], amount: int) -> None:
        if amount <= 0:
            return
        for d in reversed(draws):
            if amount == 0:
                break
            take = min(d["amount"], amount)
            b = self.bench(d["bid"])
            b.occupied[d["member"]] -= take
            if b.occupied[d["member"]] <= 0:
                b.occupied[d["member"]] = 0
            amount -= take

    def complete_order(self, oid: str, actual_used: int) -> Order:
        o = self._orders.get(oid)
        if o is None:
            raise UnknownOrder(oid)
        if o.status != "open":
            raise InvalidAmount(f"order {oid} is {o.status}")
        if actual_used < 0 or actual_used > o.required:
            raise InvalidAmount(actual_used)
        o_used = actual_used
        spent = _consume(o.draws, o_used)
        # release the whole reservation, then permanently consume the actual
        self._release(o.draws, o.required)
        for sp in spent:
            b = self.bench(sp["bid"])
            b.spent[sp["member"]] = b.spent.get(sp["member"], 0) + sp["amount"]
        o.actual_used = o_used
        o.status = "completed"
        self.journal.append(
            "order_completed", oid=oid, actual_used=o_used,
            released=o.required, spent=spent,
        )
        return o

    def cancel_order(self, oid: str) -> Order:
        o = self._orders.get(oid)
        if o is None:
            raise UnknownOrder(oid)
        if o.status != "open":
            raise InvalidAmount(f"order {oid} is {o.status}")
        self._release(o.draws, o.required)
        o.status = "cancelled"
        self.journal.append("order_cancelled", oid=oid, released=o.required)
        return o

    # -- receipts ---------------------------------------------------------
    def resend_receipt(self, receipt: dict) -> dict:
        """Re-deliver an old receipt; it must reconcile to the original ledger."""
        seq = receipt.get("seq")
        entry = None
        for e in self.journal.entries:
            if e.seq == seq:
                entry = e
                break
        if entry is None or entry.kind != "order_opened":
            raise StaleEntry(f"no original order receipt at seq {seq}")
        if entry.data.get("oid") != receipt.get("oid"):
            raise StaleEntry("receipt does not match the original ledger")
        return entry.data

    # -- derived views ----------------------------------------------------
    def occupancy_by_member(self, process: str) -> Dict[str, int]:
        out: Dict[str, int] = {}
        for b in self._benches.values():
            if b.process != process:
                continue
            for m, amt in b.occupied.items():
                out[m] = out.get(m, 0) + amt
        return out

    def funding_shortfall(self, process: str) -> int:
        """Allocated guarantee that upstream no longer funds after a refund."""
        verified = sum(
            self.alliance.verified_guarantee(m, process) for m in self._permitted
        )
        allocated = sum(
            b.allocated_total for b in self._benches.values() if b.process == process
        )
        return max(0, allocated - verified)

    def connectivity(self) -> dict:
        return {
            "accounting_online": self.accounting_online,
            "benches": {bid: b.online for bid, b in self._benches.items()},
        }

    def snapshot(self) -> dict:
        return {
            "benches": {
                bid: {
                    "process": b.process,
                    "online": b.online,
                    "allocations": dict(b.allocations),
                    "occupied": dict(b.occupied),
                    "spent": dict(b.spent),
                }
                for bid, b in self._benches.items()
            },
            "orders": {
                oid: {
                    "process": o.process,
                    "required": o.required,
                    "copies": o.copies,
                    "draws": list(o.draws),
                    "status": o.status,
                    "actual_used": o.actual_used,
                }
                for oid, o in self._orders.items()
            },
            "accounting_online": self.accounting_online,
        }

"""The creative alliance's financial seat.

Members add funds in two ways that matter for machine liability:

* ``promotion``  - may only be used for publicity ("只准用于宣传").
* ``guarantee``  - underwrites a *named process* ("承担指定工序的履约担保").

A third category, ``sponsorship`` (普通附名赞助), is a plain named
sponsorship.  It is tracked and can be displayed, but it may **not** be
used to offset machine liability ("普通附名赞助不能拿来抵机器责任").

Lifecycle rules encoded here:

* An unconfirmed addition has **no** effect on any balance; it is only
  displayed together with the time it was proposed
  ("未确认的增补只展示提出时间").
* Only a *confirmed refund* reduces the real balance
  ("确认退款才减少真实余额"); a merely proposed refund does nothing.
* The finance seat knows, per member, the named real amount still
  responsible for the current shift ("签出各家仍对当班负责的具名实额").
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, List, Optional, Set

from .errors import (
    DuplicateContribution,
    InvalidAmount,
    InvalidKind,
    InvalidTransition,
    OverRefund,
    UnknownContribution,
    UnknownMember,
    UnknownProcess,
)
from .journal import Journal

PROMOTION = "promotion"
GUARANTEE = "guarantee"
SPONSORSHIP = "sponsorship"

# Categories that may back machine / printing liability.
MACHINE_ELIGIBLE = frozenset({GUARANTEE})


@dataclass
class Contribution:
    cid: str
    member: str
    category: str
    amount: int
    process: Optional[str]
    proposed_at: int
    confirmed: bool = False
    confirmed_seq: Optional[int] = None
    refunded: int = 0  # total of *confirmed* refunds only


@dataclass
class Refund:
    rid: str
    cid: str
    amount: int
    proposed_at: int
    confirmed: bool = False
    confirmed_seq: Optional[int] = None


class Alliance:
    def __init__(self) -> None:
        self.journal = Journal()
        self._members: Set[str] = set()
        self._processes: Set[str] = set()
        self._contributions: Dict[str, Contribution] = {}
        self._refunds: Dict[str, Refund] = {}
        self._next_cid = 0
        self._next_rid = 0

    # -- reference data ---------------------------------------------------
    def register_member(self, member: str) -> None:
        if member in self._members:
            return
        self._members.add(member)
        self.journal.append("member_registered", member=member)

    def register_process(self, process: str) -> None:
        if process in self._processes:
            return
        self._processes.add(process)
        self.journal.append("process_registered", process=process)

    def _require_member(self, member: str) -> None:
        if member not in self._members:
            raise UnknownMember(member)

    def _require_process(self, process: Optional[str]) -> None:
        if process is not None and process not in self._processes:
            raise UnknownProcess(process)

    # -- contribution proposals ------------------------------------------
    def _propose(
        self,
        member: str,
        category: str,
        amount: int,
        process: Optional[str],
        proposed_at: int,
    ) -> Contribution:
        self._require_member(member)
        if amount <= 0:
            raise InvalidAmount(amount)
        if category == GUARANTEE:
            if process is None:
                raise UnknownProcess("guarantee requires a named process")
            self._require_process(process)
        elif process is not None:
            # promotion / sponsorship are not tied to a process
            raise InvalidKind(f"{category} must not name a process")
        self._next_cid += 1
        cid = f"C{self._next_cid:04d}"
        c = Contribution(cid, member, category, amount, process, proposed_at)
        self._contributions[cid] = c
        self.journal.append(
            "contribution_proposed",
            cid=cid,
            member=member,
            category=category,
            amount=amount,
            process=process,
            proposed_at=proposed_at,
        )
        return c

    def propose_promotion(self, member: str, amount: int, proposed_at: int) -> Contribution:
        return self._propose(member, PROMOTION, amount, None, proposed_at)

    def propose_guarantee(
        self, member: str, amount: int, process: str, proposed_at: int
    ) -> Contribution:
        return self._propose(member, GUARANTEE, amount, process, proposed_at)

    def propose_sponsorship(self, member: str, amount: int, proposed_at: int) -> Contribution:
        return self._propose(member, SPONSORSHIP, amount, None, proposed_at)

    # -- confirmation -----------------------------------------------------
    def confirm(self, cid: str) -> Contribution:
        c = self._contributions.get(cid)
        if c is None:
            raise UnknownContribution(cid)
        if c.confirmed:
            return c
        c.confirmed = True
        c.confirmed_seq = self.journal.append("contribution_confirmed", cid=cid).seq
        return c

    # -- refunds ----------------------------------------------------------
    def propose_refund(self, cid: str, amount: int, proposed_at: int) -> Refund:
        c = self._contributions.get(cid)
        if c is None:
            raise UnknownContribution(cid)
        if not c.confirmed:
            raise InvalidTransition("cannot refund an unconfirmed contribution")
        if amount <= 0:
            raise InvalidAmount(amount)
        already = c.refunded + self._pending_refund_amount(cid)
        if already + amount > c.amount:
            raise OverRefund(f"{cid}: refund {amount} exceeds refundable remainder")
        self._next_rid += 1
        rid = f"R{self._next_rid:04d}"
        r = Refund(rid, cid, amount, proposed_at)
        self._refunds[rid] = r
        self.journal.append(
            "refund_proposed", rid=rid, cid=cid, amount=amount, proposed_at=proposed_at
        )
        return r

    def confirm_refund(self, rid: str) -> Refund:
        r = self._refunds.get(rid)
        if r is None:
            raise UnknownContribution(rid)
        if r.confirmed:
            return r
        c = self._contributions[r.cid]
        # Re-check against the *confirmed* balance at confirmation time.
        if c.refunded + r.amount > c.amount:
            raise OverRefund(f"{rid}: confirms beyond refundable remainder")
        r.confirmed = True
        r.confirmed_seq = self.journal.append("refund_confirmed", rid=rid, cid=r.cid).seq
        c.refunded += r.amount
        return r

    def _pending_refund_amount(self, cid: str) -> int:
        return sum(
            r.amount for r in self._refunds.values() if r.cid == cid and not r.confirmed
        )

    # -- balances ---------------------------------------------------------
    def confirmed_balance(self, member: str, category: str, process: Optional[str] = None) -> int:
        total = 0
        for c in self._contributions.values():
            if c.member != member or c.category != category or not c.confirmed:
                continue
            if process is not None and c.process != process:
                continue
            total += c.amount - c.refunded
        return total

    def verified_guarantee(self, member: str, process: str) -> int:
        """Machine-eligible, confirmed guarantee balance for a process."""
        return self.confirmed_balance(member, GUARANTEE, process)

    def machine_eligible(self, member: str, process: str) -> int:
        """Only guarantees count; promotions and sponsorships never do."""
        return sum(
            self.confirmed_balance(member, cat, process)
            for cat in MACHINE_ELIGIBLE
        )

    def pending_display(self, member: str) -> List[dict]:
        """Unconfirmed additions, shown only with their proposed time."""
        return [
            {"cid": c.cid, "amount": c.amount, "category": c.category,
             "process": c.process, "proposed_at": c.proposed_at}
            for c in self._contributions.values()
            if c.member == member and not c.confirmed
        ]

    def shift_report(self, process: str) -> Dict[str, dict]:
        """Sign out each member's named real amount for the current shift.

        ``signed`` is the confirmed machine-eligible guarantee.  Unconfirmed
        top-ups are surfaced separately with only their proposal time.
        """
        self._require_process(process)
        report: Dict[str, dict] = {}
        for member in sorted(self._members):
            eligible = self.machine_eligible(member, process)
            report[member] = {
                "member": member,
                "signed_guarantee": self.verified_guarantee(member, process),
                "machine_eligible": eligible,
                "proposed": self.pending_display(member),
            }
        return report

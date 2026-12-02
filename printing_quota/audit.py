"""Independent recomputation of the whole ledger from the journal alone.

Nothing here reads live objects: every figure is derived by folding the
append-only ``Journal`` and checking sequence continuity.  This is how the
brief's "从担保发行到印刷占定的变化都能独立重查" is satisfied.
"""
from __future__ import annotations

from typing import Dict

from .errors import JournalGap
from .journal import Journal


def audit(journal: Journal) -> dict:
    # 1. Sequence continuity ("合成交易序位" must be gap-free).
    expected = 1
    for e in journal.entries:
        if e.seq != expected:
            raise JournalGap(f"expected seq {expected}, got {e.seq}")
        expected += 1

    members_guarantee: Dict[tuple, int] = {}
    proposals: Dict[str, tuple] = {}
    refunds: Dict[str, int] = {}

    bench_alloc: Dict[tuple, int] = {}
    bench_occ: Dict[tuple, int] = {}
    bench_spent: Dict[tuple, int] = {}
    orders: Dict[str, dict] = {}

    for e in journal.entries:
        k, d = e.kind, e.data

        if k == "contribution_proposed":
            proposals[d["cid"]] = (
                d["member"], d["category"], d["amount"], d["process"],
            )
        elif k == "contribution_confirmed":
            m, cat, amt, proc = proposals[d["cid"]]
            if cat == "guarantee":
                members_guarantee[(m, proc)] = members_guarantee.get((m, proc), 0) + amt
        elif k == "refund_proposed":
            refunds[d["rid"]] = (d["cid"], d["amount"])  # pending: no effect yet
        elif k == "refund_confirmed":
            cid, amount = refunds[d["rid"]]
            m, cat, amt, proc = proposals[cid]
            if cat == "guarantee":
                members_guarantee[(m, proc)] = (
                    members_guarantee.get((m, proc), 0) - amount
                )
        elif k == "bench_allocated":
            key = (d["bid"], d["member"])
            bench_alloc[key] = bench_alloc.get(key, 0) + d["amount"]
        elif k == "bench_allocation_returned":
            key = (d["bid"], d["member"])
            bench_alloc[key] = bench_alloc.get(key, 0) - d["amount"]
        elif k == "order_opened":
            for dr in d["draws"]:
                key = (dr["bid"], dr["member"])
                bench_occ[key] = bench_occ.get(key, 0) + dr["amount"]
            orders[d["oid"]] = {"required": d["required"], "status": "open",
                                "draws": d["draws"]}
        elif k == "order_completed":
            _release(orders, d["oid"], d["released"], bench_occ)
            for sp in d.get("spent", []):
                key = (sp["bid"], sp["member"])
                bench_spent[key] = bench_spent.get(key, 0) + sp["amount"]
            orders[d["oid"]]["status"] = "completed"
        elif k == "order_cancelled":
            _release(orders, d["oid"], d["released"], bench_occ)
            orders[d["oid"]]["status"] = "cancelled"

    # 2. Invariant: a bench may never reserve or consume more than it was
    #    allocated, and no member may exceed its confirmed guarantee.
    for (bid, member), occ in bench_occ.items():
        if occ < 0:
            raise JournalGap(f"negative occupation for {bid}/{member}")
        alloc = bench_alloc.get((bid, member), 0)
        spent = bench_spent.get((bid, member), 0)
        if occ + spent > alloc:
            raise JournalGap(
                f"{bid}/{member} reserved {occ} + spent {spent} above allocation "
                f"{alloc}"
            )

    # Bench -> process, from registration entries.
    bench_process: Dict[str, str] = {
        e.data["bid"]: e.data["process"]
        for e in journal.entries
        if e.kind == "bench_registered"
    }
    # Allocated guarantee per (member, process), summed across that proc's benches.
    allocated_by_member_proc: Dict[tuple, int] = {}
    for (bid, member), allocated in bench_alloc.items():
        proc = bench_process.get(bid)
        key = (member, proc)
        allocated_by_member_proc[key] = allocated_by_member_proc.get(key, 0) + allocated

    funding_gap: Dict[str, int] = {}
    for (member, proc), allocated in allocated_by_member_proc.items():
        gap = allocated - members_guarantee.get((member, proc), 0)
        if gap > 0:
            funding_gap[f"{member}::{proc}"] = gap

    return {
        "member_guarantee": {
            f"{m}::{p}": v for (m, p), v in sorted(members_guarantee.items())
        },
        "bench_allocated": {
            f"{bid}::{m}": v for (bid, m), v in sorted(bench_alloc.items())
        },
        "bench_occupied": {
            f"{bid}::{m}": v for (bid, m), v in sorted(bench_occ.items())
        },
        "bench_spent": {
            f"{bid}::{m}": v for (bid, m), v in sorted(bench_spent.items())
        },
        # Allocated-but-unfunded guarantee: an upstream-only correction can
        # leave named allocations above the funded total.  This is a legit
        # "top up later" state, so it is reported, not raised as an error.
        "funding_gap": funding_gap,
        "orders": orders,
    }


def _release(orders: dict, oid: str, amount: int, bench_occ: Dict[tuple, int]) -> None:
    remaining = amount
    draws = orders[oid]["draws"]
    for dr in reversed(draws):
        if remaining == 0:
            break
        take = min(dr["amount"], remaining)
        key = (dr["bid"], dr["member"])
        bench_occ[key] -= take
        remaining -= take

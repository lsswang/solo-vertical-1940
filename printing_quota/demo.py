"""End-to-end demo: from guarantee issuance to print occupation, then audit.

Run with:  python3 -m printing_quota.demo
"""
from __future__ import annotations

import json

from .alliance import Alliance
from .audit import audit
from .factory import Factory

PROC = "binding"


def show(title: str) -> None:
    print(f"\n=== {title} ===")


def main() -> None:
    a = Alliance()
    for m in ("studio_alpha", "studio_beta", "studio_gamma"):
        a.register_member(m)
    a.register_process(PROC)

    f = Factory(a)
    f.register_bench("press_north", PROC)
    f.register_bench("press_south", PROC)
    for m in ("studio_alpha", "studio_beta", "studio_gamma"):
        f.permit_guarantor(m)
    f.allow_returner("studio_alpha")

    show("1. Contributions: two kinds of money, only one backs the machine")
    c_a = a.propose_guarantee("studio_alpha", 4, PROC, proposed_at=100)
    a.confirm(c_a.cid)
    c_b = a.propose_guarantee("studio_beta", 3, PROC, proposed_at=100)
    a.confirm(c_b.cid)
    a.confirm(a.propose_promotion("studio_gamma", 5, proposed_at=100).cid)
    a.confirm(a.propose_sponsorship("studio_gamma", 5, proposed_at=100).cid)
    print("alpha verified guarantee:", a.verified_guarantee("studio_alpha", PROC))
    print("beta  verified guarantee:", a.verified_guarantee("studio_beta", PROC))
    print("gamma machine-eligible (promo+sponsor ignored):",
          a.machine_eligible("studio_gamma", PROC))

    show("2. Unconfirmed top-up shows only its proposed time")
    pending = a.propose_guarantee("studio_beta", 2, PROC, proposed_at=120)
    print("beta still signed:", a.verified_guarantee("studio_beta", PROC))
    print("pending display:", a.pending_display("studio_beta"))

    show("3. Issue named guarantee to each bench")
    f.allocate("press_north", "studio_alpha", 4)
    f.allocate("press_north", "studio_beta", 3)
    print("north capacity:", f.bench_capacity("press_north"))

    show("4. Open the initial six-copy job; occupation recorded")
    order = f.open_order("job_initial", PROC, 6, {"press_north": 6}, copies=6)
    print("order:", order.oid, "copies:", order.copies, "status:", order.status)
    print("north occupied:", f.bench("press_north").occupied)
    print("north free:", f.bench("press_north").free())

    show("5. Upstream-only correction: beta confirms a refund of 2")
    r = a.propose_refund(c_b.cid, 2, proposed_at=130)
    a.confirm_refund(r.rid)
    print("beta verified now:", a.verified_guarantee("studio_beta", PROC))
    print("factory funding shortfall:", f.funding_shortfall(PROC), "(to be topped up)")

    show("6. Disconnection drill: 10 total, one press drew only 2, rush = 4")
    g = Alliance()
    for m in ("alpha", "beta"):
        g.register_member(m)
    g.register_process(PROC)
    h = Factory(g)
    h.register_bench("bench_x", PROC)
    h.register_bench("bench_y", PROC)
    for m in ("alpha", "beta"):
        h.permit_guarantor(m)
    a2 = g.propose_guarantee("alpha", 10, PROC, proposed_at=1); g.confirm(a2.cid)
    b2 = g.propose_guarantee("beta", 4, PROC, proposed_at=1); g.confirm(b2.cid)
    h.allocate("bench_x", "alpha", 2)
    h.allocate("bench_y", "alpha", 8)
    h.allocate("bench_y", "beta", 4)
    print("connectivity:", h.connectivity())
    h.set_accounting_online(False)
    print("after accounting seat cut:")
    for d in h.diagnose(4):
        verdict = "CAN answer" if d["can_answer"] else "MUST wait"
        print(f"  {d['bid']}: {verdict} ({d['reason']})")
    h.open_order("rush", PROC, 4, {"bench_y": 4}, copies=4)
    print("bench_y printed the rush offline within its own allocation")

    show("7. Independent audit of the first ledger")
    rep = audit(a.journal)
    print(json.dumps(rep, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()

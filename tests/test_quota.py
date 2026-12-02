import unittest

from printing_quota import Alliance, Factory, GUARANTEE, PROMOTION, SPONSORSHIP, audit
from printing_quota.errors import (
    AccountingOffline,
    DuplicateOrder,
    InsufficientAllocation,
    OverRefund,
    StaleEntry,
    UnauthorizedReturn,
    UnknownProcess,
)


PROC = "binding"  # the named process ("指定工序")


def fresh():
    """Fresh alliance with real (unique) member names and a named process."""
    a = Alliance()
    for m in ("studio_a", "studio_b", "studio_c"):
        a.register_member(m)
    a.register_process(PROC)
    return a


def confirm_guarantee(a, member, amount, process=PROC, proposed_at=1):
    return a.confirm(a.propose_guarantee(member, amount, process, proposed_at).cid)


class ContributionTests(unittest.TestCase):
    def test_unconfirmed_topup_only_shows_proposed_time(self):
        a = fresh()
        confirm_guarantee(a, "studio_a", 4)
        pending = a.propose_guarantee("studio_a", 3, PROC, proposed_at=20).cid
        # unconfirmed must not touch the real balance
        self.assertEqual(a.verified_guarantee("studio_a", PROC), 4)
        shown = a.pending_display("studio_a")
        self.assertEqual(len(shown), 1)
        self.assertEqual(shown[0]["proposed_at"], 20)
        self.assertEqual(
            set(shown[0]),
            {"cid", "amount", "category", "process", "proposed_at"},
        )

    def test_only_confirmed_refund_reduces_real_balance(self):
        a = fresh()
        confirm_guarantee(a, "studio_b", 3)
        c = [c for c in a._contributions.values() if c.member == "studio_b"][0]
        r = a.propose_refund(c.cid, 2, proposed_at=5)
        # proposed refund: still 3
        self.assertEqual(a.verified_guarantee("studio_b", PROC), 3)
        a.confirm_refund(r.rid)
        self.assertEqual(a.verified_guarantee("studio_b", PROC), 1)

    def test_over_refund_rejected(self):
        a = fresh()
        confirm_guarantee(a, "studio_a", 4)
        c = [c for c in a._contributions.values() if c.member == "studio_a"][0]
        with self.assertRaises(OverRefund):
            a.propose_refund(c.cid, 5, proposed_at=2)

    def test_promotion_and_sponsorship_cannot_back_machine(self):
        a = fresh()
        a.confirm(a.propose_promotion("studio_c", 5, proposed_at=1).cid)
        a.confirm(a.propose_sponsorship("studio_c", 5, proposed_at=1).cid)
        self.assertEqual(a.machine_eligible("studio_c", PROC), 0)
        self.assertEqual(a.confirmed_balance("studio_c", PROMOTION), 5)
        self.assertEqual(a.confirmed_balance("studio_c", SPONSORSHIP), 5)

    def test_guarantee_requires_named_process(self):
        a = fresh()
        with self.assertRaises(UnknownProcess):
            a.propose_guarantee("studio_a", 2, "nope", proposed_at=1)


class InitialPlanTests(unittest.TestCase):
    """初案甲有效四、乙三，两人均可承保，开六份并留下实际占用。"""

    def setUp(self):
        self.a = fresh()
        confirm_guarantee(self.a, "studio_a", 4)
        confirm_guarantee(self.a, "studio_b", 3)
        self.f = Factory(self.a)
        self.f.register_bench("press_1", PROC)
        self.f.register_bench("press_2", PROC)
        self.f.permit_guarantor("studio_a")
        self.f.permit_guarantor("studio_b")

    def test_initial_plan_opens_six_with_occupation(self):
        self.f.allocate("press_1", "studio_a", 4)
        self.f.allocate("press_1", "studio_b", 2)
        order = self.f.open_order("job_initial", PROC, 6, {"press_1": 6}, copies=6)
        self.assertEqual(order.copies, 6)
        self.assertEqual(order.status, "open")
        self.assertEqual(self.f.bench("press_1").occupied_total, 6)
        self.assertEqual(self.f.bench("press_1").free(), 0)

    def test_upstream_only_refund_leaves_five_funded_and_two_waiting(self):
        """只改上游，乙确认退款二份，余五应待补。"""
        self.f.allocate("press_1", "studio_a", 4)
        self.f.allocate("press_1", "studio_b", 3)
        self.f.open_order("job_seven", PROC, 7, {"press_1": 7}, copies=7)
        # upstream-only correction: confirmed refund of 2 from B
        c = [c for c in self.a._contributions.values() if c.member == "studio_b"][0]
        r = self.a.propose_refund(c.cid, 2, proposed_at=9)
        self.a.confirm_refund(r.rid)
        self.assertEqual(self.a.verified_guarantee("studio_a", PROC), 4)
        self.assertEqual(self.a.verified_guarantee("studio_b", PROC), 1)
        # factory still holds 7 named; upstream funds only 5 -> 2 to top up
        self.assertEqual(self.f.funding_shortfall(PROC), 2)

    def test_keep_seven_but_factory_occupies_two(self):
        """保持原七份，把厂里甲已占的量改为两份，也只剩五。"""
        self.f.allocate("press_1", "studio_a", 4)
        self.f.allocate("press_1", "studio_b", 3)
        # keep the 7-copy plan but only occupy A=2, B=3 at the factory
        order = self.f.open_order("job_seven", PROC, 5, {"press_1": 5}, copies=7)
        self.assertEqual(order.copies, 7)
        self.assertEqual(self.f.bench("press_1").occupied_total, 5)
        self.assertEqual(self.f.bench("press_1").free(), 2)
        # upstream is unchanged at 7
        self.assertEqual(self.f.funding_shortfall(PROC), 0)


class DisconnectTests(unittest.TestCase):
    """Two-bench first quota, then the 10 / 2 / 4 disconnection case."""

    def setUp(self):
        self.a = Alliance()
        for m in ("alpha", "beta"):
            self.a.register_member(m)
        self.a.register_process(PROC)
        self.f = Factory(self.a)
        self.f.register_bench("bench_x", PROC)
        self.f.register_bench("bench_y", PROC)
        for m in ("alpha", "beta"):
            self.f.permit_guarantor(m)

    def test_standard_online_order_must_open(self):
        """一笔两台初额充足、确认处在线的标准订单必能开。"""
        confirm_guarantee(self.a, "alpha", 4)
        confirm_guarantee(self.a, "beta", 3)
        self.f.allocate("bench_x", "alpha", 4)
        self.f.allocate("bench_y", "beta", 3)
        order = self.f.submit_standard_order(
            "job_std", PROC, 6, {"bench_x": 4, "bench_y": 2}, copies=6
        )
        self.assertEqual(order.status, "open")

    def test_ten_case_check_connectivity_then_break_accounting(self):
        """十份合计、一厂只划二份、急单四份：先查联通，断会计席再验谁等。"""
        confirm_guarantee(self.a, "alpha", 10)
        confirm_guarantee(self.a, "beta", 4)
        self.f.allocate("bench_x", "alpha", 2)   # factory X only drew 2
        self.f.allocate("bench_y", "alpha", 8)
        self.f.allocate("bench_y", "beta", 4)

        # 1. Check connectivity first ("先查两台联通").
        conn = self.f.connectivity()
        self.assertTrue(conn["accounting_online"])
        self.assertTrue(conn["benches"]["bench_x"])
        self.assertTrue(conn["benches"]["bench_y"])

        # 2. Before actually printing, break the accounting seat.
        self.f.set_accounting_online(False)

        # 3. Which bench can answer a 4-copy rush order right now?
        diag = {d["bid"]: d for d in self.f.diagnose(4)}
        # bench_x holds only 2 -> must wait; bench_y holds 12 -> can answer.
        self.assertFalse(diag["bench_x"]["can_answer"])
        self.assertTrue(diag["bench_y"]["can_answer"])

        # 4. Even offline, bench_y can print within its own allocation.
        order = self.f.open_order("rush", PROC, 4, {"bench_y": 4}, copies=4)
        self.assertEqual(order.status, "open")

        # 5. A fresh allocation needing the offline accounting seat must wait.
        with self.assertRaises(AccountingOffline):
            self.f.allocate("bench_x", "alpha", 1)


class IdleReturnTests(unittest.TestCase):
    def setUp(self):
        self.a = fresh()
        self.f = Factory(self.a)
        self.f.register_bench("press_1", PROC)
        self.f.register_bench("press_2", PROC)
        confirm_guarantee(self.a, "studio_a", 2)
        confirm_guarantee(self.a, "studio_b", 2)
        self.f.permit_guarantor("studio_a")
        self.f.permit_guarantor("studio_b")
        self.f.allow_returner("studio_a")
        self.f.allocate("press_1", "studio_a", 2)
        self.f.allocate("press_2", "studio_b", 2)

    def test_unauthorized_return_rejected(self):
        with self.assertRaises(UnauthorizedReturn):
            self.f.return_allocation("press_1", "studio_a", 1, authorized_by="studio_b")

    def test_authorized_idle_return_then_redistribute(self):
        # press_1's idle 2 for studio_a is returned, then re-divided to press_2
        self.f.return_allocation("press_1", "studio_a", 2, authorized_by="studio_a")
        self.assertEqual(self.f.bench("press_1").allocated_total, 0)
        self.f.allocate("press_2", "studio_a", 2)
        self.assertEqual(self.f.bench("press_2").allocations["studio_a"], 2)

    def test_cannot_return_occupied_guarantee(self):
        self.f.open_order("job", PROC, 2, {"press_1": 2}, copies=2)
        with self.assertRaises(InsufficientAllocation):
            self.f.return_allocation("press_1", "studio_a", 2, authorized_by="studio_a")


class OrderLifecycleTests(unittest.TestCase):
    def setUp(self):
        self.a = fresh()
        confirm_guarantee(self.a, "studio_a", 5)
        self.f = Factory(self.a)
        self.f.register_bench("press_1", PROC)
        self.f.permit_guarantor("studio_a")
        self.f.allocate("press_1", "studio_a", 5)

    def test_completion_consumes_actual_and_releases_rest(self):
        o = self.f.open_order("j1", PROC, 5, {"press_1": 5}, copies=5)
        self.f.complete_order("j1", actual_used=3)
        self.assertEqual(o.actual_used, 3)
        self.assertEqual(self.f.bench("press_1").occupied_total, 0)  # reservation gone
        self.assertEqual(self.f.bench("press_1").spent_total, 3)     # 3 consumed
        self.assertEqual(self.f.bench("press_1").free(), 2)          # 5 - 3 spent

    def test_cancel_returns_all(self):
        self.f.open_order("j2", PROC, 4, {"press_1": 4}, copies=4)
        self.f.cancel_order("j2")
        self.assertEqual(self.f.bench("press_1").free(), 5)

    def test_duplicate_order_rejected(self):
        self.f.open_order("j3", PROC, 2, {"press_1": 2}, copies=2)
        with self.assertRaises(DuplicateOrder):
            self.f.open_order("j3", PROC, 2, {"press_1": 2}, copies=2)

    def test_stale_receipt_rejected(self):
        self.f.open_order("j4", PROC, 2, {"press_1": 2}, copies=2)
        with self.assertRaises(StaleEntry):
            self.f.resend_receipt({"seq": 999, "oid": "j4"})


class AuditTests(unittest.TestCase):
    def test_audit_recomputes_from_journal(self):
        a = fresh()
        confirm_guarantee(a, "studio_a", 4)
        confirm_guarantee(a, "studio_b", 3)
        f = Factory(a)
        f.register_bench("press_1", PROC)
        f.permit_guarantor("studio_a")
        f.permit_guarantor("studio_b")
        f.allocate("press_1", "studio_a", 4)
        f.allocate("press_1", "studio_b", 2)
        f.open_order("job", PROC, 6, {"press_1": 6}, copies=6)
        f.complete_order("job", actual_used=5)

        rep = audit(a.journal)
        self.assertEqual(rep["member_guarantee"]["studio_a::binding"], 4)
        self.assertEqual(rep["member_guarantee"]["studio_b::binding"], 3)
        self.assertEqual(rep["bench_allocated"]["press_1::studio_a"], 4)
        self.assertEqual(rep["bench_allocated"]["press_1::studio_b"], 2)
        # completed with 5 used -> reservation released, 5 now spent
        self.assertEqual(sum(rep["bench_occupied"].values()) + sum(rep["bench_spent"].values()), 5)

    def test_audit_matches_live_snapshot(self):
        a = fresh()
        confirm_guarantee(a, "studio_a", 4)
        f = Factory(a)
        f.register_bench("press_1", PROC)
        f.permit_guarantor("studio_a")
        f.allocate("press_1", "studio_a", 4)
        f.open_order("job", PROC, 3, {"press_1": 3}, copies=3)
        rep = audit(a.journal)
        self.assertEqual(
            rep["bench_occupied"].get("press_1::studio_a", 0),
            f.bench("press_1").occupied_total,
        )

    def test_audit_reports_funding_gap_after_upstream_refund(self):
        a = fresh()
        confirm_guarantee(a, "studio_a", 4)
        confirm_guarantee(a, "studio_b", 3)
        f = Factory(a)
        f.register_bench("press_1", PROC)
        f.permit_guarantor("studio_a")
        f.permit_guarantor("studio_b")
        f.allocate("press_1", "studio_a", 4)
        f.allocate("press_1", "studio_b", 3)
        c = [c for c in a._contributions.values() if c.member == "studio_b"][0]
        r = a.propose_refund(c.cid, 2, proposed_at=9)
        a.confirm_refund(r.rid)
        rep = audit(a.journal)
        self.assertEqual(rep["member_guarantee"]["studio_b::binding"], 1)
        self.assertEqual(rep["funding_gap"]["studio_b::binding"], 2)

    def test_audit_detects_over_occupation(self):
        a = fresh()
        confirm_guarantee(a, "studio_a", 2)
        f = Factory(a)
        f.register_bench("press_1", PROC)
        f.permit_guarantor("studio_a")
        f.allocate("press_1", "studio_a", 2)
        f.open_order("job", PROC, 2, {"press_1": 2}, copies=2)
        # tamper: fabricate an over-occupation entry beyond the allocation
        f.journal.append(
            "order_opened",
            oid="bad",
            process=PROC,
            required=4,
            copies=4,
            draws=[{"bid": "press_1", "member": "studio_a", "amount": 4}],
        )
        with self.assertRaises(Exception):
            audit(a.journal)


if __name__ == "__main__":
    unittest.main()

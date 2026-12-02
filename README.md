# Joint-printing quota ledger (三家画室合买印版)

A standalone, replayable ledger for a creative alliance that pools money to
buy a shared printing block, and for the print factory that runs it.  The
brief reads as a set of accounting rules; this package encodes them
literally, with a single append-only journal so every balance can be
re-derived independently.

## The prose → the model

| Prose | Model |
| --- | --- |
| 创作联盟 / 财务席 | `printing_quota.Alliance` |
| 只准用于宣传的加款 | `PROMOTION` contribution |
| 承担指定工序的履约担保 | `GUARANTEE` contribution (named `process`) |
| 普通附名赞助（不能抵机器责任） | `SPONSORSHIP` contribution |
| 未确认的增补只展示提出时间 | `pending_display()`; unconfirmed never moves a balance |
| 确认退款才减少真实余额 | `confirm_refund()` is the only balance reduction |
| 签出各家仍对当班负责的具名实额 | `Alliance.shift_report(process)` |
| 印刷厂 / 工序台 | `Factory` / `Bench` |
| 订单所需担保 | `Order.required` |
| 准许作为担保者的成员 | `Factory.permit_guarantor()` |
| 实际还占用的金额 | `Bench.occupied` (reserved) / `Bench.spent` (consumed) |
| 可提前划拨具名担保 | `Factory.allocate()` (the chosen method) |
| 断联在自己划到的余额内开印 | `Bench.free()`; `Factory.open_order` needs no accounting seat |
| 邻台闲额须收到有权归还后才能再分 | `Factory.return_allocation(authorized_by=...)` |
| 保留集合余额、每次开印前即时占定 | **not implemented** (the alternative, unchosen method) |
| 从担保发行到印刷占定独立重查 | `printing_quota.audit` |
| 合成交易序位 | every `Journal` entry carries a gap-free `seq` |
| 重送旧回执要用原账 | `Factory.resend_receipt()` reconciles against the journal |

## The two-bench scenario, step by step

The disconnect drill (`demo.py` step 6, `DisconnectTests`):

1. Fund the alliance so the two benches together can back 10 copies.
2. Issue named guarantee: `bench_x` gets 2, `bench_y` gets 12 (e.g. 8 + 4).
3. **Check connectivity first** — both accounting seat and benches report online.
4. Break the accounting seat (`set_accounting_online(False)`).
5. Ask for the 4-copy rush job: `diagnose(4)` says `bench_x` **must wait**
   (it holds only 2) and `bench_y` **can answer** (it holds 12).
6. `bench_y` opens the job offline, inside its own allocation.
7. A *new* allocation that needs the offline accounting seat waits for
   recovery (`AccountingOffline`).

The brief's "two-bench standard order must always open" is
`Factory.submit_standard_order` (test `test_standard_online_order_must_open`).

## Occupation, consumption, cancellation

* Opening an order **reserves** guarantee (`occupied`).
* Completing it releases the reservation and permanently records actual
  usage in `spent` — "完工实际耗用…会改变余额".
* Cancelling releases the whole reservation — "取消会改变余额".
* An upstream-only refund never silently invalidates the factory's named
  allocation; `audit()` reports a `funding_gap` ("余五应待补").

## Run it

```bash
python3 -m unittest discover -s tests -v
python3 -m printing_quota.demo
```

No third-party dependencies (Python 3.11+, standard library only).

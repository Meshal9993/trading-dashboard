# Stage 4 evidence · Automated simulated trading

Measured December 3, 2026, on `part4-3`. Constructed offline prices and mocked
vision/analyst/reviewer responses only; no live AI/Yahoo or brokerage calls.
The real Vue chart, FastAPI routes, SQLite transactions and paper accounting ran.
All scenario controls are exclusively in `backend/tests/evidence/`.

## Final automated results

- [Backend](backend-tests.txt): 494 passed in 15.16s.
- [Frontend](frontend-tests.txt): 160 passed across 14 files in 1.21s.
- [Production build](production-build.txt): passed in 1.01s, 38 modules.
- [Stage 4 smoke result](browser/run-acoc1c7n/smoke-result.json): PASS.
- [Browser assertions](browser/run-acoc1c7n/browser-results.json): PASS, zero uncaught browser errors.
- [Independent SQLite assertions](browser/run-acoc1c7n/database-results.json): PASS.
- [Stage 3 regression](review-regression/run-_6bd09cf/smoke-result.json): PASS, read-only review preserved.
- [Preservation/credential-pattern check](preservation-check.json): PASS.
- [Cleanup probes](cleanup-check.json): PASS, final test server ports closed.
- [Files added/updated for this stage](CHANGED_FILES.md).

## Screenshots and captured chart

- [Pending BUY](browser/run-acoc1c7n/stage4-pending-buy.png): validated order waits for later observed execution.
- [Partial sale/P&L](browser/run-acoc1c7n/stage4-partial-sale-pnl.png): $710 cash, 3 shares, $10 realized and $30 unrealized.
- [Final account](browser/run-acoc1c7n/stage4-final-account.png): $1,025 cash, 0 shares, $25 realized.
- [Three successful fills](browser/run-acoc1c7n/stage4-filled-orders.png): buy 4 at $100, sell 1 at $110, sell 3 at $105.
- [Reviewer veto](browser/run-acoc1c7n/stage4-reviewer-veto.png): no order from vetoed proposal.
- [Stop pending order](browser/run-acoc1c7n/stage4-stop-pending-order.png): fourth order rejected, fill count remains three.
- [Stop pending model](browser/run-acoc1c7n/stage4-stop-pending-model.png): late analyst reply cannot trade.
- [Mobile panel](browser/run-acoc1c7n/stage4-mobile.png): 390px layout, stopped state and final account.
- [Actual upward-crossover PNG](browser/run-acoc1c7n/bot-upward-chart.png): byte-for-byte match to the SQLite vision image; chart cutoff uses its frozen snapshot.

Desktop/fill-history/mobile screenshots were visually inspected. These are
controlled test observations, not live prices or evidence of model profitability.
The instructor result uses a controlled intermediate HOLD and an explicit
Stop/new Start changing the sell quantity to the full remaining position.

## Logs, earlier runs and corrections

The final run retains [backend](browser/run-acoc1c7n/backend.log),
[frontend](browser/run-acoc1c7n/frontend.log),
[browser](browser/run-acoc1c7n/browser.log),
[Chrome](browser/run-acoc1c7n/chrome.log),
[Chrome startup](browser/run-acoc1c7n/chrome-startup.json) and
[database checker](browser/run-acoc1c7n/database.log) logs.
`browser/run-trs6j6gq` and `browser/run-o07mh25g` are earlier successful checks.
The final run additionally asserts and screenshots the visible fill prices.

[An intermediate backend log](backend-test-placement-failure.txt) records one
misplaced test assertion (492 passes/one failure), corrected before the final
494-pass run. [The initial Stage 3 regression](review-regression/run-2g_ctb27/smoke-result.json)
records the reload/input readiness race. The harness now waits for a new document
before entering the saved decision ID; every assertion remains enabled, and
[the corrected run](review-regression/run-_6bd09cf/browser-results.json) passed.

No SQLite files, browser profiles, private environment files or credentials are
retained here. Disposable fixture databases were inspected before cleanup.
`report.md`, saved private market/account data, HEAD, `main` and `part4-2` heads
are unchanged. No dependencies were installed and no commit/push was made.
See [the verification details](../../../verification.md#part-43-stage-4--automated-simulated-trading)
for assumptions and limitations.

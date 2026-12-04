# Stage 4 files

This lists Stage 4 additions/edits, including integration with the uncommitted
Stages 1–3 implementation. It is not a claim that earlier-stage files in the
working tree were all introduced by Stage 4.

## Backend

- `backend/app/db/bot.py`: additive run, ownership, unique candle-step and immutable event ledger.
- `backend/app/db/database.py`: initialize the bot schema.
- `backend/app/schemas/bot.py`: strict Start, chart analysis and capture-failure requests.
- `backend/app/services/bot.py`: discovery, snapshot/vision/analyst/review coordination, Stop, timeouts and recovery.
- `backend/app/services/bot_execution.py`: transactional queue, next-observation fill guard, expiration/cancellation and outcome audit.
- `backend/app/services/paper.py`: reuse one transactional submit/execution path with optional bot guards and atomic outcomes; preserve manual orders.
- `backend/app/main.py`: bot injection, API routes, lifecycle and bounded chart request handling.

## Frontend

- `frontend/src/App.vue`: mount the bot panel with selected account, timeframe and SMA periods.
- `frontend/src/components/BotPanel.vue`: Start/Stop, frozen chart capture, analyst/review results, orders and account/P&L.
- `frontend/src/services/botClient.js`: same-origin bot requests, retries and safe failure handling.
- `frontend/tests/BotPanel.test.js`, `frontend/tests/botClient.test.js`: 26 deterministic control/client cases.

## Backend and browser tests

- `backend/tests/test_bot.py`, `backend/tests/test_bot_execution.py`: 47 coordinator/guard/accounting cases, including restart and immutable ownership checks.
- `backend/tests/evidence/stage4_server.py`: disposable fixture tape, clock and controlled role replies; never imported by production.
- `backend/tests/evidence/stage4_browser.mjs`: actual UI/chart/Stop/duplicate/accounting/mobile assertions and screenshots.
- `backend/tests/evidence/stage4_database.py`: independent SQL evidence/fill/account audit checks.
- `backend/tests/evidence/stage3_browser.mjs`: preserve all review assertions while fixing reload/input readiness ordering.
- `scripts/smoke.py`: isolated Stage 4 scenario selection and all-mock environment.

## Documentation/evidence

- `README.md`, `AGENTS.md`: controls, API, safeguards, commands and scope.
- `docs/design.md`: schema, identities, immutability and atomicity.
- `docs/design-pipeline.md`: discovery/capture/roles/execution/Stop/restart and limitations.
- `docs/verification.md`: measured results, expected versus observed, retained harness failures.
- `docs/evidence/part4-3/stage4/`: test/build logs, real browser screenshots, SQL/browser JSON results, cleanup and preservation checks.

No report, video, private database, protected branch or dependency changes were
part of this stage. No commit or push was made.

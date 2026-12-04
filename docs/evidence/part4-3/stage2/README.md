# Part 4.3 Stage 2 evidence

Local verification on December 3, 2026. Every market price and model response in
this evidence is a constructed offline fixture. No live model was contacted.

## Final results

- [Backend tests](backend-tests.txt): **355 passed in 7.28s**.
- [Frontend tests](frontend-tests.txt): **102 passed in 829ms**.
- [Production build](production-build.txt): **PASS in 794ms**.
- [Preservation and cleanup](preservation-check.json): protected report/branches
  and saved database/sidecars unchanged; local test servers stopped.
- [Final Stage 2 browser run](browser/run-tia60n_b/): **PASS** with actual Vue,
  chart pixels, FastAPI and SQLite against deterministic offline providers.
- [Existing trading browser regression](trading-regression/run-d2_hff9h/):
  **PASS**, including three simulated fills, $25 realized P&L and $988 backtest equity.

## Screenshots and data

- [Submitted frozen chart PNG](browser/run-tia60n_b/frozen-chart.png)
- [Snapshot workspace](browser/run-tia60n_b/stage2-workspace.png)
- [Grounded chat](browser/run-tia60n_b/stage2-grounded-chat.png)
- [Simulated vision outage](browser/run-tia60n_b/stage2-vision-unavailable.png)
- [Mobile layout](browser/run-tia60n_b/stage2-mobile.png)
- [Browser assertions](browser/run-tia60n_b/browser-results.json)
- [Read-only SQLite comparison](browser/run-tia60n_b/database-results.json)
- [Browser cleanup/isolation result](browser/run-tia60n_b/smoke-result.json)
- [Final PNG parser validation](final-png-validation.json): the actual retained
  browser PNG is accepted after additional malformed-metadata hardening.

The captured PNG is 1296×556 pixels. Its bytes match the SQLite BLOB and SHA-256
`9c126fea018ec4fbe95450bc01a484646c14fc94dec75f27f687badfbc3b70e8`.
The five frozen candles end at close 19 with SMA 16/13/up; a later fixture close
999 appears on the live chart but cannot enter the saved capture. The mock
vision provider does not perform visual recognition. Snapshot metadata is
provenance matching, not cryptographic pixel attestation.

## Earlier attempts

- [Sandbox launch failure](browser/run-04bqevdo/smoke-result.json): loopback
  binding denied before startup; resolved by local-server execution permission.
- [Readiness failure](browser/run-u1tqhn5i/browser.log): harness accessed the
  Vue form too early; corrected with the visible-button readiness wait.
- [Pixel-fixture failure](browser/run-phs0nshi/browser.log): the original flat
  candles had no red bodies; richer offline observations preserved the exact
  close/SMA example and satisfied the unchanged red/green pixel check.
- [First complete pass](browser/run-2ibi7n_i/smoke-result.json): passed before
  mobile screenshot review prompted the final stacked-control adjustment.

## Stage 2 source changes

Stage 1's uncommitted changes are preserved. This milestone adds or extends:

- Backend: `backend/app/main.py`, `backend/app/db/database.py`,
  `backend/app/db/ai_interactions.py`, `backend/app/schemas/ai_interaction.py`,
  `backend/app/services/ai_interactions.py`,
  `backend/app/services/interaction_providers.py`,
  `backend/app/services/png_evidence.py`.
- Frontend: `frontend/src/App.vue`,
  `frontend/src/components/DecisionWorkspace.vue`,
  `frontend/src/components/MarketChart.vue`, `frontend/src/services/aiClient.js`,
  `frontend/src/services/chartCapture.js`, `frontend/vite.config.js`.
- Tests: `backend/tests/conftest.py`, `backend/tests/test_ai_interactions.py`,
  `frontend/tests/MarketChart.test.js`, `frontend/tests/DecisionWorkspace.test.js`,
  `frontend/tests/aiClient.test.js`, `frontend/tests/chartCapture.test.js`,
  `frontend/tests/chartCaptureFixtures.js`.
- Browser harness: `scripts/smoke.py`,
  `backend/tests/evidence/stage2_server.py`,
  `backend/tests/evidence/stage2_browser.mjs`,
  `backend/tests/evidence/stage2_database.py`.
- Documentation: `README.md`, `AGENTS.md`, `docs/design.md`,
  `docs/design-pipeline.md`, `docs/verification.md`, and this evidence directory.

The browser scenario uses an isolated database/profile and removes them on exit.
Only screenshots, logs and measured assertions are retained here. No private
database, browser profile, provider key or credential is included.

See [verification details and limits](../../../verification.md#part-43-stage-2--frozen-chart-analysis-and-grounded-chat).

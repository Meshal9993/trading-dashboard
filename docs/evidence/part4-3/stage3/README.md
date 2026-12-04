# Part 4.3 Stage 3 evidence

Local verification on December 3, 2026. All prices and analyst/reviewer outputs
are constructed offline fixtures. No live model or paid API was contacted.

## Final checks

- [Backend tests](backend-tests.txt): **437 passed in 11.08s**.
- [Frontend tests](frontend-tests.txt): **134 passed in 1.38s**.
- [Production build](production-build.txt): **PASS in 1.45s**.
- [Stage 3 browser](browser/run-1s164djv/smoke-result.json): **PASS**.
- [Browser assertions](browser/run-1s164djv/browser-results.json).
- [Read-only SQLite comparison](browser/run-1s164djv/database-results.json).
- [Stage 2 browser regression](stage2-regression/run-3xam1lb8/smoke-result.json): **PASS**.
- [Preservation/cleanup](preservation-check.json): protected branches, report and
  saved database/sidecars unchanged; test server ports closed.

## Screenshots

- [Supported approval](browser/run-1s164djv/stage3-approved.png)
- [Independent veto](browser/run-1s164djv/stage3-veto.png)
- [Both agents agree; Python rejects](browser/run-1s164djv/stage3-python-rejection.png)
- [Simulated reviewer outage](browser/run-1s164djv/stage3-unavailable.png)
- [Malformed reviewer response](browser/run-1s164djv/stage3-malformed.png)
- [Saved review on mobile](browser/run-1s164djv/stage3-mobile.png)
- [Exact reviewed chart PNG](browser/run-1s164djv/reviewed-chart.png)

Five decisions produced five reviewer calls. Identical approval/failure retries
made no extra calls; changed chart evidence returned a conflict. A late correction
did not change the frozen close of 19. The unaffordable BUY 100 was rejected by
Python despite the controlled reviewer's approval. SQLite retained zero orders,
fills or P&L entries, $1,000 cash and zero shares.

No automated check failed in the final runs. The tests use actual chart pixels,
UI, routes and SQLite, with external/model connections mocked. Live reasoning,
vision accuracy, automated execution and voice are not verified by this evidence.

## Stage 3 changed files

Existing uncommitted Stage 1/2 work remains preserved. Stage 3 adds or extends:

- Backend: `backend/app/main.py`, `backend/app/db/database.py`,
  `backend/app/db/reviews.py`, `backend/app/schemas/decision.py`,
  `backend/app/schemas/review.py`, `backend/app/services/reviews.py`,
  `backend/app/services/review_provider.py`.
- Frontend: `frontend/src/components/DecisionReview.vue`,
  `frontend/src/components/DecisionWorkspace.vue`,
  `frontend/src/services/aiClient.js`.
- Tests: `backend/tests/conftest.py`, `backend/tests/test_reviews.py`,
  `backend/tests/test_review_provider.py`,
  `frontend/tests/DecisionReview.test.js`,
  `frontend/tests/DecisionWorkspace.test.js`, `frontend/tests/aiClient.test.js`,
  `frontend/tests/reviewFixtures.js`.
- Browser harness: `scripts/smoke.py`,
  `backend/tests/evidence/stage3_server.py`,
  `backend/tests/evidence/stage3_browser.mjs`,
  `backend/tests/evidence/stage3_database.py`.
- Documentation: `README.md`, `AGENTS.md`, `docs/design.md`,
  `docs/design-pipeline.md`, `docs/verification.md`, and this evidence directory.

No database, browser profile, credential or provider key is retained here.
See [expected versus observed results and limits](../../../verification.md#part-43-stage-3--independent-agent-review).

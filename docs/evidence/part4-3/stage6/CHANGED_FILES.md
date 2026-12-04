# Stage 6A changed files

These changes extend the existing uncommitted Stages 1–5 work.

- `backend/app/services/openai_decisions.py`: four strict HTTP adapters and safe named-category translation.
- `backend/app/services/decision_provider.py`, `interaction_providers.py`, `review_provider.py`: default mocks and gated real factories.
- `backend/app/db/live_verification.py`, `backend/app/services/live_verification.py`: immutable quota/usage/reservation ledger and serialized admission.
- `backend/app/services/voice_monitor.py`: bounded server-side attach, watchdog and closure/recovery.
- `backend/app/services/voice_provider.py`, `voice.py`, `backend/app/db/voice.py`: guarded real voice integration and safe remote lifecycle audit.
- `backend/app/services/bot.py`, `bot_execution.py`: prevent automation in verification mode.
- `backend/app/services/decisions.py`, `ai_interactions.py`, `reviews.py`: explicit safe invalid-output handling; existing Python checks preserved.
- `backend/app/main.py`, `backend/app/db/database.py`: shared guard injection, lifecycle, offline feed enforcement, separate database requirement and status endpoint.
- `backend/run.py`, `backend/.env.example`: permitted opt-in settings; private `.env` unchanged.
- `backend/tests/conftest.py`: keep verification disabled during normal tests.
- `backend/tests/test_openai_decisions.py`, `test_live_verification.py`, `test_live_verification_integration.py`, `test_voice_monitor.py`: offline adapter, guard, API and cleanup tests.
- `backend/tests/test_voice_provider.py`: existing HTTP tests adapted to the required monitor/guard contract.
- `scripts/smoke.py`: explicitly disable live verification in every browser regression.
- `README.md`, `AGENTS.md`, `docs/design.md`, `docs/design-pipeline.md`, `docs/verification.md`: configuration, contracts, limitations and actual results.
- `docs/evidence/part4-3/stage6/`: measured logs, screenshots and check results.

No frontend production behavior, report, video, private database or protected
branch history was edited in Stage 6A. Frontend tests/build and browser workflows
were rerun for compatibility. No dependencies, commit or push.

# Stage 5 files

These additions/edits build on the existing uncommitted Stages 1–4 work.

## Backend

- `backend/app/schemas/voice.py`: strict evidence selectors, bounded SDP/questions.
- `backend/app/db/voice.py`: immutable frozen session context and lifecycle events.
- `backend/app/services/voice.py`: selected-record grounding, local lifecycle/expiry/recovery, mock follow-ups; no trading writer.
- `backend/app/services/voice_provider.py`: deterministic mock and separately gated documented GPT-Live HTTP exchange.
- `backend/app/db/database.py`: additive voice schema initialization.
- `backend/app/main.py`: injected voice provider, routes, safe errors, bounded/no-store requests and lifecycle recovery.
- `backend/run.py`, `backend/.env.example`: voice mock/disabled defaults and permitted backend-only settings; private `.env` untouched.
- `backend/tests/conftest.py`: force voice offline by default in tests.
- `backend/tests/test_voice.py`, `backend/tests/test_voice_provider.py`: 84 offline API/provider cases.

## Frontend

- `frontend/src/components/LiveVoice.vue`: Start/Stop, mode/microphone status, failures, playback controls and mock questions.
- `frontend/src/components/DecisionWorkspace.vue`: pass selected frozen snapshot/analyst to voice panel.
- `frontend/src/services/voiceClient.js`: same-origin endpoints, safe errors and strict context/session validation.
- `frontend/src/services/voiceConnection.js`: WebRTC tracks/channel/SDP/events, microphone ownership and bounded cleanup.
- `frontend/tests/LiveVoice.test.js`, `frontend/tests/voiceClient.test.js`, `frontend/tests/voiceConnection.test.js`, `frontend/tests/voiceFixtures.js`: 48 deterministic voice cases and supporting doubles.

## Browser, documentation and evidence

- `backend/tests/evidence/stage5_server.py`, `stage5_browser.mjs`, `stage5_database.py`: disposable fixture, browser lifecycle checks, screenshots and unchanged-SQL verification.
- `scripts/smoke.py`: Stage 5 scenario and explicit offline voice settings.
- `README.md`, `AGENTS.md`, `docs/design.md`, `docs/design-pipeline.md`, `docs/verification.md`: contract, controls, boundaries, measured checks and live-verification limits.
- `docs/evidence/part4-3/stage5/`: measured unit/build/browser/SQL logs, screenshots, preservation and teardown checks.

No report, video, private database or protected branch history was edited. No
dependencies were installed and no commit/push was made.

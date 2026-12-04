# Stage 6A evidence

Measured December 3, 2026. **Offline fixtures only; no paid requests or live
voice sessions.** HTTP and server-side WebSocket adapters use injected doubles.
Chrome browser regressions run the real Vue/FastAPI/SQLite application with
disposable recorded/synthetic fixture data. No private environment is loaded.

- [Backend](backend-tests.txt): 715 passed in 24.83s.
- [Frontend](frontend-tests.txt): 208 passed in 1.05s.
- [Build](production-build.txt): passed in 432ms.
- [All browser results](browser-regressions.json): five scenarios passed.
- [Part 4.2 trading](part4-2-regression/run-5inm0nay/smoke-result.json).
- [Chart/chat](stage2-regression/run-tk56n22x/smoke-result.json).
- [Independent review](stage3-regression/run-o1xooalo/smoke-result.json).
- [Bot](stage4-regression/run-vo2xgku8/smoke-result.json).
- [Bot SQL accounting](stage4-regression/run-vo2xgku8/database-results.json): three fills, $1,025 cash / $25 realized.
- [Voice lifecycle](stage5-regression/run-wqdn7spx/smoke-result.json): injected microphone/WebRTC, no actual audio.
- [Preservation/security scan](preservation-check.json): passed.
- [Cleanup](cleanup-check.json): all ten server ports closed.
- [Changed files](CHANGED_FILES.md).
- [Initial backend failure](initial-backend-failure.txt): retained compatibility failure, corrected before final passing run.

Each browser run directory includes actual screenshots, logs, browser assertions
and independent SQLite result JSON. No SQLite database, browser profile, audio,
private SDP or credentials are included. Model names/HTTP payloads are tested
offline; their appearance in logs/screenshots does not establish a live call.

See [verification](../../../verification.md#part-43-stage-6a--offline-provider-verification)
for the API token-cap limitation, conservative cost accounting, corrected
intermediate failures and requirements before paid verification. No report edit,
commit, push or dependency installation occurred.

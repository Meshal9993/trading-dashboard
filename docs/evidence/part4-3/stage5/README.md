# Stage 5 evidence · Read-only voice

Measured December 3, 2026, on `part4-3`. **Offline verification only.** Chrome
rendered the actual Vue app and called FastAPI/SQLite. Microphone, peer, incoming
audio/transcripts and provider responses were injected doubles; no physical
microphone, actual spoken reply or OpenAI connection was verified.

## Results

- [Backend](backend-tests.txt): 578 passed in 20.17s, including 84 voice tests.
- [Frontend](frontend-tests.txt): 208 passed, 17 files, 1.07s.
- [Build](production-build.txt): passed in 790ms, 42 modules.
- [Voice smoke](browser/run-8wetphcx/smoke-result.json): PASS.
- [Browser assertions](browser/run-8wetphcx/browser-results.json): PASS, zero uncaught errors.
- [Protected SQLite record comparison](browser/run-8wetphcx/database-results.json): PASS, 16 tables unchanged.
- [Existing bot regression](trading-regression/run-lna7in9k/smoke-result.json): PASS.
- [Bot accounting](trading-regression/run-lna7in9k/database-results.json): three fills, $1,025 cash, zero shares, $25 realized P&L.
- [Preservation and credential scan](preservation-check.json).
- [Cleanup probes](cleanup-check.json).
- [Changed-file list](CHANGED_FILES.md).
- [Final voice fixture tests](voice-final-fixture-tests.txt): 84 passed after representing synthetic credential markers as runtime fragments.

## Screenshots

- [Mock grounding and action refusal](browser/run-8wetphcx/stage5-mock-read-only.png): snapshot/agents/SMA, follow-up account question, missing P&L and refusal to buy.
- [Injected WebRTC state](browser/run-8wetphcx/stage5-injected-webrtc.png): connected/microphone UI and synthetic transcript, **not evidence of live audio**.
- [Denied microphone](browser/run-8wetphcx/stage5-permission-denied.png).
- [Connection failure](browser/run-8wetphcx/stage5-connection-failed.png).
- [Controlled expiry](browser/run-8wetphcx/stage5-expired.png).
- [390px mobile layout](browser/run-8wetphcx/stage5-mobile.png).

Desktop and mobile screenshots were visually inspected. Test-only provider/media
switches exist exclusively in `backend/tests/evidence/`. The default mock opens
no microphone. The injected transport scenario acquired/released six tracks,
peers and channels; one additional permission request was denied.

## Logs and qualifications

The successful run includes [backend](browser/run-8wetphcx/backend.log),
[frontend](browser/run-8wetphcx/frontend.log),
[browser](browser/run-8wetphcx/browser.log),
[Chrome](browser/run-8wetphcx/chrome.log),
[Chrome startup](browser/run-8wetphcx/chrome-startup.json) and
[SQL](browser/run-8wetphcx/database.log) logs.
The initial [failed startup](run-ka2ux5co/smoke-result.json) and
[frontend log](run-ka2ux5co/frontend.log) document the bundled Node /
Rollup library-signing issue. The successful run used the existing temporary
Node copy from earlier verification; nothing was installed or bypassed in tests.
The [initial credential-pattern scan](credential-scan-fixture-matches.json)
matched deliberately fake privacy-test markers; the final preservation scan is
clear after the equivalent runtime-fragment representation.

Disposable database/browser profiles were removed. No audio, private SDP,
credentials or SQLite files are stored in this evidence directory. The standard
API key is backend-only. No report edit, commit, push or paid/live call was made.
Real microphone/speaker quality, spoken grounding and remote finalization remain
pending approval. See [verification](../../../verification.md#part-43-stage-5--read-only-voice).

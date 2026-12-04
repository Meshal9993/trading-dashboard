# Agent instructions

## Project context

Trading Dashboard for IST 402, Assignment 4, Part 4.3 Stage 6A, built on the completed
Part 4.2 application. The selected stack is Vue 3, FastAPI, SQLite, WebSockets,
and Yahoo Finance.

## Authorized scope

- Official Prompt 05 is authorized: approved yfinance 0.2.66 in the existing
  backend environment, bounded AAPL WebSocket verification, tests, and documentation.
- Official Prompt 06 is authorized: decoded raw-message persistence, durable
  duplicate-aware arrival journal, explicit correction links, tests and schema docs.
- Official Prompt 07 is authorized: one-minute candles calculated read-only from
  saved raw observations, cumulative-volume rules, completion status, tests and docs.
- Official Prompt 07A is authorized: regular-session calendar-aware aggregation
  for 1m/5m/15m/1h/1d, timeframe history API, as-of safety, tests and documentation.
- Preserve candle history and polling. Prompts 08 and 09 are now authorized.
- Keep coverage/completion separate; do not treat missing minutes as known zero.
- Keep unknown candle volume as null and completion metadata outside the six fields.
- Never infer raw-message corrections solely from matching source timestamps.
- Preserve all accepted receipt events and their durable arrival sequence.

- Step 5 covers end-to-end verification and submission evidence for the existing
  Vue/FastAPI/SQLite/WebSocket dashboard.
- Save actual screenshots and measured test results under `docs/evidence/part4-1/`.
- Clearly distinguish real Yahoo data, controlled historical replay, mocked failures,
  and mocked revisions. Never claim unobserved live-market behavior as verified.
- Do not create `report.md`; the project owner will write the report.
- Test-only evidence control routes must never be added to the production app.
- Maintain the existing free Yahoo polling and FastAPI/SQLite backend.
- Never label polled, delayed, or historical data as real-time.
- Yahoo chart data has no source revision counter; local snapshot revisions must
  be identified as locally generated, not provider sequence numbers.
- Do not use paid APIs.
- Keep real keys only in the ignored, owner-private `backend/.env`. Never print
  its contents, place a key in `VITE_` variables, or copy credentials to evidence.
  Use the explicit `python -m backend.run` launcher to load that file in the
  backend process only. Tests must use temporary files and noncredential sentinels.
- Do not commit or push without explicit approval from the project owner.
- Preserve existing work and remote history; never force-push without authorization.

## Conventions

- Keep Vue code under `frontend/` and FastAPI code under `backend/`.
- Keep database access in `backend/app/db/` and validated models in `backend/app/schemas/`.
- Put future Yahoo Finance integration and business logic in backend services.
- Store timezone-aware timestamps as UTC. Use source revisions when available;
  for Yahoo chart snapshots, assign local revisions atomically and document the
  ordering limitation. Preserve history and reject conflicts for explicit versions.
- Never commit secrets, local environment files, SQLite databases, virtual
  environments, generated output, or dependency directories.
- Update README.md and docs/design.md when behavior or setup changes.
- Run `backend/.venv/bin/python -m pytest backend/tests -q` from the repository root.
- Run `npm test` and `npm run build` from `frontend/` after frontend changes.
- Keep synthetic market fixtures exclusively in tests; never ship demo prices.
- Preserve TradingView chart attribution. Keep WebSocket and HTTP access same-origin.
- Report validation results and checks that could not be run.

## Current authorized milestone

Part 4.2 includes SMA indicators, simulated paper trading, P&L, backtesting,
and offline automated verification. Preserve the Part 4.1 observation recording,
candle calculation, polling fallback, and read-only replay.
Document actual results in docs/verification.md and docs/design-pipeline.md.
Do not create report.md; the project owner writes it.

## Part 4.2 automated verification

- Run `backend/.venv/bin/python scripts/smoke.py` from the repository root to
  check SMA, simulated orders, P&L, and backtesting in a headless browser.
- Keep both Yahoo workers disabled in CI and browser smoke tests. Seed a
  disposable SQLite database and use an isolated browser profile. Put fixture
  controls exclusively under `backend/tests/`.
- Verify that teardown stops the servers and browser. Compare the saved
  database and SQLite sidecars before and after the smoke test. Keep local
  databases, browser profiles, and credentials out of evidence.
- Save measured logs and screenshots under `docs/evidence/part4-2/`. Scripts
  should return a failing exit status for a failed check.
- Ask for approval before installing any missing local dependencies or browsers.

## Part 4.3 Stage 1

- Stage 1 authorizes immutable decision snapshots, append-only SQLite audit
  records, an injected analysis-only BUY/SELL/HOLD decision API, and offline tests.
- Default to the deterministic mock provider. Real-provider configuration is
  prepared but live requests remain disabled; never make paid provider calls.
- Keep snapshot capture separate from analysis. Preserve the exact market,
  receipt-prefix and simulated-account context under a stable saved snapshot ID.
- Model proposals require strict validation. A valid Stage 1 result is still
  ineligible for execution; this pipeline must never submit orders or change
  account balances, fills or P&L.
- Stage 2 adds read-only vision/chat and Stage 3 adds independent review below.
  Stage 4 adds simulated automation below; voice remains a later stage. Preserve report.md and existing features; do not
  commit or push without authorization.

## Part 4.3 Stage 2

- Stage 2 authorizes frozen chart PNG analysis, grounded saved-context chat,
  independent injected text/vision providers, audit records and offline tests.
- Capture the actual frozen workstation chart only. Match saved candles, SMA
  values, symbol, timeframe and cutoff before exporting; never mix live/future
  data into a snapshot capture. Preserve TradingView attribution.
- Keep verified Python facts separate from provider interpretations. Chat and
  chart analysis are read-only and must never submit paper orders or change
  positions, cash, fills or P&L.
- Default text and vision to deterministic mocks. Prepared real-provider
  configuration remains disabled; no live or paid calls are authorized.
- Clearly state that metadata matching does not cryptographically attest
  uploaded pixels and the vision mock does not perform visual recognition.
- Save measured Stage 2 logs/screenshots under `docs/evidence/part4-3/stage2/`.
  Use `backend/.venv/bin/python scripts/smoke.py --scenario stage2` with a
  disposable database and mocked external connections. Preserve Stage 1 tests,
  its decision expiry policy, report.md and the protected branch histories.

## Part 4.3 Stage 3

- Stage 3 authorizes independent analyst/reviewer coordination, immutable review
  audits, a visible Vue review panel, and deterministic verification only.
- Default to separate mock roles. Real analyst, reviewer, text and vision calls
  remain disabled. Never treat model agreement as permission to execute.
- Review the original snapshot and optional exact saved chart PNG. Preserve both
  role outputs and separate reviewer vetoes from Python fact-validation errors.
- Python must reject stale, unsupported, malformed or unaffordable proposals even
  if the reviewer approves. Recheck account/freshness after the provider await.
- One durable claim per analyst decision prevents duplicate reviewer calls.
  Cache failures as well as approvals. Changed evidence conflicts; new analysis
  needs a new analyst decision. Startup must fail unfinished claims closed.
- Keep the single-worker startup/recovery assumption explicit. A recorded
  approval is historical and remains `execution_eligible: false` in Stage 3.
- Run `backend/.venv/bin/python scripts/smoke.py --scenario stage3` with an
  isolated SQLite database and test-only fixtures. Save actual logs/screenshots
  in `docs/evidence/part4-3/stage3/`; verify account isolation and teardown.
- Preserve Stages 1/2, report.md and protected branch heads. Stage 4 adds simulated
  automation below; voice remains a later stage. Do not commit or push without authorization.

## Part 4.3 Stage 4

- Stage 4 authorizes explicitly started simulated automation using frozen
  snapshots, actual chart capture, mock vision/analyst/reviewer and the existing
  paper execution/accounting function. No brokerage adapter or live AI call.
- Keep Stage 1–3 analysis/review routes read-only. Approval alone is never
  execution permission. Stage 4 must check crossover agreement, cash, position,
  quantity, account state, freshness and run generation before queue and fill.
- Queue orders for a later eligible raw observation; never fill at a known
  signal close or a saved future replay price. Replay queue boundaries use the
  account cursor and durable arrival sequence, including tied receipt times.
- Preserve unique account/strategy/symbol/timeframe/candle claims across runs,
  restarts and revisions. Never retry a skipped candle into a second trade.
- Stop must commit before cancelling pending bot work, block late role replies
  and preserve manual orders. Restart stops runs; never automatically resume.
- Keep ownership and event audits immutable and save fills/account/P&L outcomes
  in the same SQLite transaction as paper execution. No provider await inside
  a write transaction. Missing chart capture/provider errors must fail closed.
- The dashboard is required for actual PNG capture (30-second capture timeout).
  Keep the one-worker assumption, 180-second snapshot/live-age checks and
  explicit skips for missed completed candles documented.
- Run the full backend/frontend checks and
  `backend/.venv/bin/python scripts/smoke.py --scenario stage4`. Save actual logs
  and screenshots under `docs/evidence/part4-3/stage4/`, keep test fixtures out of
  production, and verify private databases/report/protected heads unchanged.
- Preserve existing features and mock defaults. Voice remains outside this
  stage. Do not modify report.md, commit, push or install dependencies without
  separate authorization.

## Part 4.3 Stage 5

- Stage 5 authorizes read-only GPT-Live WebRTC integration and deterministic
  verification. Default `VOICE_PROVIDER=mock`, `VOICE_LIVE_ENABLED=false`.
  Do not make live/paid calls without separate explicit authorization.
- Check official OpenAI docs before changing model/session/event formats.
  Stage 5 uses GPT-Live (`gpt-live-1.1`, `/v1/live/sessions`), not an assumed
  legacy Realtime session shape. No WebRTC `session.start` event.
- Keep `OPENAI_API_KEY` on the backend only. Never return credentials, store
  SDP/audio, log provider error bodies or load private environment files in tests.
- Freeze selected snapshot/analyst/reviewer context and saved account outcomes
  once per session. Distinguish market cutoff from account-record capture time.
  Never silently insert future revisions or newer account state into that record.
- Voice must have no paper execution service, order tools or bot dispatcher.
  Even user/model requests for a trade cannot mutate trading records. Preserve
  the existing explicit Stage 4 bot boundary.
- Stop/context changes/unmount/failures must release local microphone, peer,
  data channel and playback; handle late permission/provider replies safely.
  Remote finalization needs `session.closed`; local audit alone cannot prove it.
- Use `backend/.venv/bin/python scripts/smoke.py --scenario stage5` with mock
  provider and browser API doubles, both Yahoo workers disabled and disposable
  SQLite. Save actual logs/screenshots under `docs/evidence/part4-3/stage5/`.
- Document live audio/accuracy verification as pending. Preserve report.md,
  videos, private databases and protected branch heads; no commits/pushes.

## Part 4.3 Stage 6A

- Real HTTP adapter implementation and offline HTTP/WebSocket verification are
  authorized. Paid calls/live voice remain prohibited until separate approval.
- Mock defaults must remain unchanged. Real roles require the shared explicit
  live-verification gate and run UUID; voice additionally requires its own flags.
- Keep maximum four nonvoice attempts, one voice attempt, one global concurrent
  lease, no retries, bounded payloads and durable unknown-cost reservations.
- Verification requires a separate database and both Yahoo workers disabled.
  Bot Start/discovery/queue/fill must remain blocked while the gate is enabled.
- Python validation and simulated paper accounting remain authoritative; no
  brokerage adapter, order tool or voice execution dispatcher is allowed.
- Preserve categorical Decisions parsing and the existing three-action scope.
  Do not invent unsupported API token-cap parameters. Document conservative
  local input/output checks and the absence of an upstream Decisions token cap.
- Keep voice monitoring server-side; attempt closure on Stop/shutdown/restart,
  require provider acknowledgement before releasing unknown voice leases, and
  retain only safe duration/usage metadata. Never log keys, raw envelopes,
  SDP, media, transcript text or private environment content.
- Run all backend/frontend checks and existing browser scenarios with offline
  fixtures. Save measured evidence under `docs/evidence/part4-3/stage6/`.
- Preserve report.md, protected branch heads and private market/account data.
  No commit, push, dependency installation or paid verification is authorized.

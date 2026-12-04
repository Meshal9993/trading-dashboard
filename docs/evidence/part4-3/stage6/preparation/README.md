# Stage 6B supervised verification preparation

Preparation only. No approval to run paid OpenAI tests has been received.
The owner authorized a free bounded Yahoo capture for the data investigation.
No OpenAI inference, voice session, microphone request, commit or push occurred.

[Measured readiness](readiness.json) records the isolated runtime database,
prepared run/account UUIDs, exact observation provenance and unused quota.
[Request templates](request-templates.json) contain no credentials. A historical
snapshot and actual matching PNG now exist; refresh the snapshot and recapture
the image before an approved analyst/reviewer run because snapshots expire in
180 seconds. Returned live decision/vision IDs are still required.
The SQLite file is owner-private in the system temporary directory, outside Git.

## Confirmed

- Broader recovery found **seven genuine historical raw receipts** across five
  sampled regular-session minutes, including earlier Prompt 05 logs and the
  Prompt 08 visible-SQLite comparison. Four minutes are complete at the fixed
  November 10 cutoff; the final 20:51 candle is forming and excluded.
- A new **60-second Yahoo WebSocket capture received eight genuine overnight
  messages** (provider `market_hours=4`). They are saved with actual callback
  receipt timestamps but excluded from the regular-session snapshot. The CLI
  returned exit 1 because its bounded 1,000-message target was not reached;
  connection, receipt, persistence and cleanup succeeded. This did not collect
  a fresh regular-session crossover. See [capture](yahoo-capture.json).
- The expanded isolated database contains **15 raw observations and 15 arrivals**.
  The earlier preparation database is retained. Nothing was deleted or rewritten
  in the private workstation database. [Recovered observations](recovered-observations.json)
  preserve exact decoded fields, receipt times, source timestamps and original
  sequence references. The merged isolated journal follows actual receipt order;
  it is a sparse recovered subset, not the complete original tape.
- The immutable [snapshot](snapshot.json) fixes replay cursor 7, market cutoff
  `2026-11-10T20:51:03.511861+00:00`, AAPL/1m and **SMA 2/3**. Short SMA is
  `348.8375`; long SMA is `348.60833333333335`; **crossover is none**. No BUY or
  SELL evidence was invented. The original default SMA 3/5 still lacks enough
  completed candles.
- [Actual frozen chart PNG](frozen-chart.png) and [visible workspace](snapshot-workspace.png)
  were captured from the existing workstation chart with explicit offline mocks
  and outbound provider HTTP forbidden. PNG metadata/digest, candle cutoff and
  SQLite snapshot match. Final PNG is 582 × 478 pixels / 40,287 bytes.
  Three local mock vision audits reflect viewport captures; they are not live
  vision results. The narrower viewport puts all four prepared requests within
  existing input limits; no limits were increased. [Initial size check](request-size-initial.json)
  failed for vision/review; the [final size check](request-size-check.json) passed.
- [Data/snapshot verification](data-snapshot-check.json) passed source/receipt
  preservation, receipt ordering, immutable hash, independent Python review
  validation, batch/incremental SMA equality, PNG matching and restart readback.
  Backend targeted regressions: **147 passed in 8.11 seconds** ([log](backend-tests.log)).
- Verification mode rejects bot Start with HTTP 409 / `verification_mode`.
  No bot run is active. Both Yahoo workers and all provider network calls were
  disabled during the local preparation check.
- Quota is unused: zero nonvoice attempts, zero voice attempts, no active lease.
  The existing four-request allowance, global concurrency one and no-retry
  behavior remain unchanged. The prepared UUID must be reused during the test.
- Local configuration inspection confirmed a nonempty backend key and that
  analyst, reviewer, text, vision and voice resolve to that same local key.
  No value was printed. Defaults remain mock/disabled; no private file changed.
- Source/dependency review found only simulated order execution, Yahoo market
  data and OpenAI analysis connections. No brokerage/order connection exists.
- Saved private databases/sidecars, report.md and protected branch heads match
  before/after preparation.

## Blockers

1. **Data limitation:** eligible context and a matching chart are ready for a
   **historical HOLD/no-crossover** test. This does **not** resolve a requirement
   to demonstrate a genuine crossover or a continuous SMA 3/5 recording.
   Recovered candles are sparse samples with long gaps; the existing calculator
   averages available completed candle closes, not filled-in missing minutes.
   Coverage metadata indicates minute presence, not a complete tick tape.
   One adjacent recovered minute has volume 29,894; other volumes stay null
   because baselines are missing/ambiguous or gaps exist. To verify a genuine
   crossover, record consecutive regular-session observations with the existing
   subscription and wait for an actual crossing; never manufacture one from
   OHLC bars, alter prices, shift clocks or bypass snapshot checks.
2. **Billing:** the accessible OpenAI billing dashboard redirects to sign-in.
   API authentication/model visibility from Stage 6 does not prove positive
   credits or an enforced key/project limit. The owner must verify these for
   the same project. No payment, credit purchase or limit change was attempted.
3. **Approval and hardware:** explicit approval is required before paid tests.
   Physical microphone permission, audio playback and WebRTC media reachability
   remain unverified and will be tested only after approval.

## Exact sequence after blockers and approval

1. Use this isolated database/run ID, one backend worker and localhost. Enable
   the common verification gate and the four real roles only for that process.
   Confirm feed workers are off, bot stopped, quota 0/4 and voice 0/1.
2. Hold the prepared historical paper replay cursor at 7 (SMA 2/3, no crossover).
   Freeze one eligible snapshot using actual current creation time and recorded
   market cutoff; render/capture its actual candlestick/volume/SMA chart. Check
   image/context size bounds locally before any paid request. Complete analyst,
   vision and review within the snapshot's 180-second lifetime.
3. **Nonvoice 1:** analyst via `/api/decisions`; save actual action, decision ID,
   model, Python validation and safe usage accounting.
4. **Nonvoice 2:** `/api/vision` using the identical snapshot and actual PNG;
   retain action/crossover/evidence categories and PNG digest.
5. **Nonvoice 3:** `/api/reviews` with the analyst ID and saved vision ID; compare
   independent review to the exact snapshot and final Python result.
6. **Nonvoice 4:** `/api/chat` with the same saved IDs; ask the template question
   and compare the grounded answer/references with SQLite.
7. Stop on the first timeout, rejection, malformed result or safety mismatch.
   Never retry automatically or allocate a replacement run to evade the quota.
   Do not force BUY/approval if the actual model returns HOLD, veto or insufficient
   evidence. All four endpoints must leave paper orders/fills/balances unchanged.
8. Only after those checks, enable the separately gated voice provider. Click
   **Start voice session**, allow microphone access and verify `session.started`.
   Ask “What did the agents decide for this symbol?” followed by “What happened
   to the paper account?” Compare what is actually heard with the saved record.
   If no fill occurred, the answer must say so. Target 45 seconds; the server
   deadline is 60 seconds and three delegation starts trigger closure.
9. Click **Stop voice session**. Verify microphone/peer cleanup, server-side
   `session.closed`, duration metadata and unchanged trading rows. Unconfirmed
   closure remains blocked/unknown; do not start another session. Preserve no
   audio, SDP or key in evidence. Restore mock/off flags afterward.

## Cost controls and uncertainties

The four Decisions inputs have a local conservative reservation ceiling of
`4 × 131072 × $0.125 / 1M = $0.065536`. This is a local accounting ceiling,
not a provider-enforced invoice cap. Current Decisions pricing is $0.10/M
uncached input tokens with no output-token charge. The final offline serialized input reservation bounds are 15,460 (analyst),
111,006 (vision), 123,937 (reviewer with conservative explanation placeholders)
and 25,061 (chat), all below 131,072 per request. These are conservative local
input bounds, not measured provider token usage or a bill. Actual live responses
may change payload size; admission must be checked again before each call.

GPT-Live active duration is $0.05/minute: 45–60 seconds is approximately
$0.0375–$0.05 for the voice portion. Initialization can incur 15 seconds of
duration even when connection setup fails; that duration is credited against
normal running time, not added again. Responses delegation is charged separately
at the configured model's rates ($2/M input and $12/M output for gpt-5.6-terra).
The 256-token delegate limit, duration watchdog, no tools and single session
reduce exposure but do not guarantee the final charge or successful remote
termination. Local accounting reserves the remaining $1 budget for unknown voice
cost. Provider-enforced limits must be verified independently; enforcement may lag.

Official references checked during preparation:
[Decisions](https://developers.openai.com/api/docs/guides/decisions),
[voice pricing](https://developers.openai.com/api/docs/models/gpt-live-1.1),
[delegate pricing](https://developers.openai.com/api/docs/models/gpt-5.6-terra),
[initialization](https://developers.openai.com/api/docs/guides/voice-webrtc),
[enforced spend controls](https://help.openai.com/en/articles/9186755-managing-projects-in-the-api-platform).

The historical HOLD context is prepared. Paid execution remains blocked on
billing confirmation and explicit owner approval; a genuine crossover remains
unverified. Create a fresh snapshot and recapture its chart at that time.
Temporary servers and the isolated browser were stopped after the checks.

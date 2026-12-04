# Prompt 08: application data pipeline

The production lifespan owns one AAPL Yahoo WebSocket subscription and one free
HTTP chart poller per server process. Run a single Uvicorn worker. Both start
independently of browser connections; both are cancelled and awaited on shutdown.
`YAHOO_STREAM_ENABLED=false` disables the subscription; `YAHOO_FEED_ENABLED=false`
disables polling. Disable both for fully offline cached operation.

## Durable observation to visible candle

1. `YahooQuoteConnection` subscribes through pinned yfinance 0.2.66. Its isolated
   adapter uses that release's `_ws.recv()` and `_decode_message` rather than the
   library's unbounded listen/reconnect loop. Upgrading yfinance requires checking
   this adapter. Open timeout is 15 seconds, receive inactivity timeout 60 seconds,
   close timeout 5 seconds; reconnect backoff starts at 2 seconds and caps at 30.
2. Normalize symbol, price and source epoch **milliseconds**; stamp backend receipt
   in UTC. Record the original decoded payload through `RawObservationRepository`.
   The SQLite transaction commits before subscribers are notified. Exact duplicates
   retain arrival journal entries; explicit corrections retain prior versions.
   Same-time differing messages are not automatically assumed to be corrections.
3. `HistoryService` calculates from committed raw observations at a captured clock.
   One-minute candles use source-time ordering, valid cumulative-volume baselines,
   and unknown volume where attribution cannot be established. Larger intervals
   use the same minutes and calendar/session alignment from Prompt 07A. Completion
   means elapsed interval, not immutable or necessarily fully covered data.
4. `/ws/candles?symbol=AAPL&timeframe=1m` sends an initial `snapshot` then `candles`
   states. Supported frames: `1m`, `5m`, `15m`, `1h`, `1d`. Dirty notifications are
   coalesced in a bounded queue; each response is authoritative for its dataset,
   with at most 2,000 bars. A five-second heartbeat recalculates age/completion.
   This is current chart state delivery, not Prompt 09 arrival-order replay.
5. Vue loads `/history?symbol=AAPL&timeframe=...&dataset=auto` and connects to the
   matching same-origin socket. A generation guard rejects old timeframe callbacks;
   sequence/as-of guards reject older HTTP responses within a connection. The
   chart updates its last bar in place, appends a new bar, and replaces series when
   an earlier bar is revised. Switching timeframe clears bars and reloads history.

Candle objects retain exactly `timestamp`, `open`, `high`, `low`, `close`, `volume`.
The envelope separately carries symbol, source, dataset, timeframe, UTC `as_of`,
sequence, per-candle coverage/completion metadata, feed status and last committed
arrival trace. Unknown volume is `null`; the volume histogram uses whitespace,
never an invented zero. The ledger and headline explicitly display Unknown.

## Availability and fallback

Browser socket state and Yahoo upstream socket/availability are separate UI fields.
A connected upstream is only available after a valid observation. Raw data is
preferred while available and its newest source observation is no older than
180 seconds. Otherwise the separately persisted polling dataset is selected; if
that has no bars, saved raw history remains visible with its actual status/age.
Datasets replace one another, never merge. Recovery resubscribes and selects raw
again after a fresh observation. Gaps during an outage cannot be reconstructed as
unreceived raw trades; coverage and unknown-volume metadata remain necessary.

The poller remains at 30 seconds by default. Yahoo sometimes appends an
instantaneous non-minute quote row to its chart response. That row stays in the
legacy SQLite history but is excluded from minute aggregation, rather than rounded
into a fabricated one-minute candle. The polling source age can reference this
latest provider row, whereas displayed bars contain only aligned minutes.

The UI says “WebSocket · delay may vary” or “Polling fallback · delayed/polled”.
Neither mode guarantees exchange real-time prices. Raw age uses the newest source
observation timestamp, not the current candle's interval start. Closed-market,
stale, loading, unavailable and browser-disconnected views retain provenance.
The regular-session calendar is not a real-time exchange-status API.

## Verification boundary

See `docs/verification.md` and `docs/evidence/part4-1/prompt08/`. Genuine Yahoo
quotes are distinguished from constructed unit fixtures and the test-only upstream
failure adapter. The adapter lives under backend tests, uses a local control file,
and adds no production control routes. No fake price source is shipped. Prompt 09
scheduled arrival-order replay remains outside this implementation.

# Prompt 09: read-only arrival-order replay

Replay is a separate dashboard mode using saved raw Yahoo observations, not the
polling candle dataset. The existing live browser client may stay connected in the
background, but its updates cannot replace replay state. Switching back restores
the live dashboard. The backend live subscription/polling lifecycle is unchanged.

## Selection and journal boundary

`GET /replay/catalog` lists supported saved symbols and their earliest/latest backend
receipt timestamps and arrival counts. Only AAPL is supported by the current
calculator/calendar; no other saved symbol is falsely offered. The controls select
an inclusive UTC **receipt-time** range, deliberately not a source-time range.
Late source observations received inside that range belong to the selection.

`GET /replay/frame?symbol=AAPL&start=<aware UTC>&end=<aware UTC>&timeframe=1m`
returns the next selected arrival and a derived chart state. `cursor=0&advance=false`
loads an empty initial state; `advance=true` steps to the next durable
`arrival_sequence`. The first response freezes `high_water`; subsequent requests
carry it so records arriving after the run begins cannot enter playback. Cursor
values must belong to the selection. No server replay session or database write is
created. Endpoint errors use 422 for invalid selections, 503 for database errors.

Only the journal prefix through the current cursor is fed to the same
`HistoryService`, `form_one_minute_candles` and `aggregate_minutes` functions used
by live mode. Equal receipt timestamps never reveal a later arrival early. Earlier
records provide correction-chain context and cumulative-volume baselines, including
quotes before the selected range. Displayed intervals are restricted to those
touched by selected arrivals already revealed; their OHLC includes earlier known
observations within the same interval. The receipt range does not slice an OHLC
bar into a new artificial candle. Source timestamps, correction IDs, duplicates,
and earlier versions are preserved. Duplicates advance the replay trace without
adding volume. Explicit revisions replace their target only at their receipt step.

## Clocks and playback controls

The envelope adds `mode=replay` and `replay` metadata: cursor, high_water, processed,
total, complete, empty, clock and exact current arrival/source/receipt/revision
trace. The calculation/replay clock is the maximum receipt time in the available
prefix, so a recorded backward system-clock adjustment cannot hide records already
received. The original current receipt time is shown separately. Source timestamps
do not become arrival ordering keys, and future-source observations remain subject
to the same calculator clock guard as live mode.

Vue shows “Replay” in the chart title, provenance pill and header. It supports
Load/restart, Play/Pause, Next observation and all five existing timeframes. Playback
steps one recorded arrival every 300 ms plus request time; it preserves ordering,
not original wall-clock spacing. Timeframe changes pause playback and recalculate
the same cursor without advancing. Range changes invalidate prior state and pending
responses. Abort/generation guards prevent stale responses crossing selections;
unmount stops timers and aborts pending frame fetches. Empty selections explicitly
say “No recorded observations in this selection.” Replay needs the local backend
and SQLite, but no Yahoo connection. Replay endpoints are ordinary production
read-only APIs, not test-control endpoints. Vite forwards `/replay` on the same origin.

## Limits

A completed playback can end within a still-forming candle: the clock freezes at
the last selected receipt, not today's wall clock or an invented end tick. Unknown
volume stays null. This first implementation reads and recalculates a journal
prefix per step; large recordings will need indexed range/prefix loading or cached
incremental calculation. No seek/speed controls, multi-symbol calendar support,
trade-complete reconstruction or original interarrival-delay scheduling is claimed.
Recording can continue independently while replay runs; to verify unchanged record
counts across runs, disable both Yahoo workers as documented in verification.

# Prompt 09A: simple moving averages and crossovers

`/history`, `/ws/candles`, and `/replay/frame` accept the optional pair
`sma_short` and `sma_long`. Both are integers from 1 through 2,000 and the
short window must be smaller. Requests without this pair retain their existing
response format. Opted-in responses add an `sma` envelope containing the two
periods and timestamped points with `short`, `long`, and `crossover` values.
The six OHLCV candle fields stay the same.

The calculation uses the selected symbol, timeframe, dataset, and snapshot
clock. Each SMA includes the current completed candle and the preceding
completed closes in its window. Unfinished candles and warm-up windows produce
null values. A missing interval contributes no row and consumes no window slot.
Volume does not affect an SMA. The first pair of unequal averages establishes
the side. Equality retains the previous side, and only a side change emits
`up` or `down`. Python compares the averages before converting them to
display values.

The backend recalculates each authoritative snapshot, including earlier
candles affected by a late observation or revision. Replay passes only the
arrival prefix available at the current cursor. Revising a candle can change
later averages and markers after the revision becomes visible. Frontend
period changes request fresh indicators for the active timeframe and replay
position. The chart draws the server values and signals through Lightweight
Charts, using timestamp alignment with the candlestick series.

Window coverage is bounded by the candles supplied in each response. Partial
interval coverage and elapsed completion remain separate. SMA signals describe
the observed closes available in that dataset.

## Prompt 09C · Simulated order execution

SQLite creates a persistent AAPL-only long account with $1,000. Buy and Sell
accept positive whole-share quantities up to 1,000,000. Orders enter a queue
without assuming a future price. Sales larger than the current position are
rejected immediately. A buy with positive cash can remain pending until its
cost is known. The shared Python `execute_paper_order` function processes
eligible orders in submission order and rechecks available cash and shares
against each fill. No shares or cash are reserved while an order is pending.
Close Position determines the entire remaining position at execution. Orders
fill in full at the observed quote price with zero fees or are rejected.

Live fills take place in the same write transaction that records a newly
received eligible raw quote. The quote must follow submission in the receipt
journal and have a later backend receipt time. Duplicates, explicit revisions,
out-of-order source times, future-dated source times, invalid prices, and
polling candles cannot trigger fills. Distinct quotes with the same source
timestamp can be eligible. A pending order waits until an eligible quote
arrives and can survive shutdown. SQLite stores cash and prices as integer
millionths of a dollar. Raw quote prices are rounded half up to that precision.

Paper replay is opt-in. A separate account is bound to its receipt range,
frozen journal high-water mark, and durable cursor. Each advance reveals one
saved observation. The same execution function takes that observation only
after the cursor passes the order's submission boundary. Repeating a step or
changing timeframe/SMA settings at the same cursor cannot cause another fill.
The original observation receipt time is recorded alongside the simulated
execution time. Chart-only replay continues through the read-only API.

`GET /paper/accounts/{account_id}` returns balances and order history.
`POST /paper/accounts/{account_id}/orders` accepts a UUID request ID, action,
and quantity for Buy or Sell. Each account has a unique request-ID constraint.
An identical retry returns the current saved state. A conflicting reuse returns
409. `POST /paper/replay/{account_id}/frame` starts the isolated account and
advances its saved range. The account is separate from the live-feed simulation.

The `paper_accounts`, `paper_orders`, and `paper_fills` tables persist balances,
queue state, and immutable fills. Each fill has one order ID and a foreign key
to the exact observation arrival. A failed write rolls back the fill, order
status, and balances together. In live mode it also rolls back the triggering
receipt so a committed observation and its execution cannot disagree.

## Prompt 09D · Paper valuation

Each fill appends a `paper_pnl_history` row in the same SQLite transaction as its
cash, share, and order updates. Buys add their cost to the position's total cost
basis. A sale removes the sold shares' proportion of that basis. The remaining
shares keep the same weighted average, and the sale realizes quantity times the
difference between fill price and average cost. The basis is stored as an exact
rational number of millionths of a dollar. Reported amounts are rounded to
millionths only after calculation.

For the zero-fee account, cash plus remaining basis minus starting cash equals
cumulative realized P&L. Unrealized P&L is open shares times valuation price minus
remaining basis. Total is the sum of the exact components, rounded once. A flat
position has zero unrealized P&L regardless of price.

The backend checks for valuations before processing fills at a new receipt and
every two seconds in live mode, so a quiet minute can complete without another
quote arriving. In paper replay the receipt-prefix cursor and replay clock fence
the calculation. A valuation uses the close of a completed regular-session
AAPL one-minute candle derived from raw WebSocket observations. An eligible
minute finishes after the latest fill's market receipt while the account has
shares. The first recorded close for that minute is retained. Later corrections
can update the chart without changing the historical valuation. Once a newer
minute has been valued, a late older minute does not roll the valuation back.
The chart's HTTP polling history remains a separate data source. The latest
saved quote or candle mark is usable for open-position P&L for 180 seconds on the
account's market clock. Unrealized and total P&L are null when it is unavailable.

History rows identify the account and AAPL symbol, fill order or candle start,
event time, price and price time, and quote or candle source. Event keys are
unique per account. Repeated requests and repeated candle checks leave a single
row for each event. Startup reconstructs fill entries from existing 09C fills
and preserves account balances. Historical candle marks start with 09D because
their original valuation times were not recorded. The existing account endpoint
returns the current P&L and historical rows along with orders and balances.

## SMA crossover backtesting

`POST /backtest/run` reads one snapshot of the raw SQLite receipt journal and
returns the results of a fresh in-memory account. It does not run the market
workers, submit orders to the live or replay account, or write tables. Input
dates are inclusive in America/New_York. The current price source is recorded
AAPL WebSocket quotes within the regular exchange session. The endpoint returns
the latest receipt clock it used, completed candle count, signals, orders,
fills, final performance, equity points, and warnings.

### Decision and fill ordering

- Process receipts by durable arrival sequence. The simulation clock never
  moves backward. The end date excludes receipts at or after the next local
  midnight. The run stops at the last recorded receipt inside the range.
- Each one-minute candle freezes when the clock reaches its end. The closing
  quote is the last available source timestamp in that minute, with original
  arrival order breaking ties. A correction can replace a quote while both
  its old and new minute are still open, keeping the original tie position.
  The boundary is processed before receipts at that exact time. Late quotes
  and revisions to frozen candles cannot alter past or later signals.
- Both SMA windows count observed completed closes. Missing intervals consume
  no slot, create no synthetic observations, and do not reset the windows.
  Windows warm up from the selected range. The chart and backtest share the
  same exact-arithmetic SMA state and crossover rule.
- A crossover up queues one whole-share buy when flat. A crossover down
  queues a close of the held shares. One order may wait at a time. Record
  other crossovers without queuing a second order while one is pending.
- A fill requires a distinct new regular-session quote with a recorded receipt
  strictly after the signal and source time at or after the signal. Duplicate,
  revised, out-of-order, or future-dated quotes cannot fill. The rolling
  source-time check allows distinct quotes with an equal source timestamp.
  Closed candles and chart fallback data supply no execution prices.

### Position and equity

The backtest reuses paper trading's long-only balance checks, exact weighted
cost basis, and P&L formulas with the requested starting cash. It fills at the
observed price with zero fees or slippage. An unaffordable buy is rejected
without a fill. Cash and execution prices are in integer millionths of a
dollar, and the cost basis remains exact until reporting.

Equity is cash plus shares times the last completed close or fill price.
Equity snapshots are taken at completed candles and fills. Reports preserve
a pending last order and mark an open position without forcing a sale.
Historical valuation uses the last recorded mark and labels its timestamp.
It does not apply the live account's wall-clock staleness threshold.

## Part 4.2 offline verification

The GitHub Actions workflow starts a fresh Linux job on every push and pull
request. Backend tests receive a temporary SQLite path and run with both
Yahoo workers disabled. The same job runs the Vue tests, builds the production
bundle, and invokes the local browser smoke command. Its evidence upload runs
even if a check fails.

The smoke runner creates a separate SQLite fixture with a recorded-arrival
sequence and launches FastAPI and Vue on loopback ports. Before Chrome opens
the dashboard, the runner verifies the same per-run token directly from
FastAPI and through Vue's API proxy. Test-only routes release fixed quotes and
advance the fixture clock after the browser checks that an order is pending.
The production app has no fixture-control routes. Chrome has its own
temporary profile.

The browser exercises the chart, settings, orders, and performance through
the regular UI. Afterward, a read-only SQLite check compares the original
fixture observations, fills, and valuation history with expected values. The
runner stops the child process groups, removes the fixture and browser profile,
and compares file fingerprints for the saved database and SQLite sidecars.
Logs and screenshots remain in the run's artifact directory.

## Part 4.3 Stage 1 · Analysis-only decisions

The API first freezes evidence with `POST /api/decision-snapshots`, then analyzes
that saved context with `POST /api/decisions` and its `snapshot_id`. GET routes
retrieve the original snapshot and decision by ID. Capture is independent of
provider invocation so later vision work can render exactly the saved candles.
Stage 1 itself contains no chart capture or chat. Stage 2 below adds those
read-only interactions; Stage 3 below adds independent review. Automation and voice remain later work.

### Frozen facts and clocks

- Only AAPL raw Yahoo WebSocket observations are eligible; the HTTP polling
  dataset remains available to the dashboard but is not silently substituted.
  Existing calendar-aware aggregation supplies 1m/5m/15m/1h/1d candles.
- Live-account snapshots use the creation clock and a committed arrival-order
  prefix received by that time. Paper-replay snapshots stop at the account's
  durable cursor; their `as_of` is the maximum receipt time through that cursor,
  or the replay start if empty. Future arrivals/revisions cannot enter early.
  This manual endpoint freezes the facts known at capture, including the current
  account; it does not reconstruct an earlier account at the candle's exact close.
  The candle's `interval_end` and the snapshot's `as_of` are separate clocks.
- The newest completed candle is selected, both SMA windows must be warmed,
  and every available interval in the active long window must have full minute
  coverage. The existing SMA rules count observed completed candles, without
  inserting prices for missing intervals. Unknown volume alone is not a failure.
- The latest completed interval may be at most 180 seconds old relative to
  `as_of`. This records data eligibility, not a guarantee of current feed
  availability, exchange real-time pricing, or an observation exactly at close.
- The snapshot copies its candle/SMA history, metadata, relevant original raw
  payloads, revisions and timestamps, account row, cash/shares, orders and P&L
  view. SQLite guards preserve this evidence independently of later revisions.
  A new context receives a new content-hash ID, with creation time included.

### Provider boundary and validation

`DecisionProvider.decide(snapshot)` is injectable and asynchronous. The default
`DeterministicMockProvider` returns an explicitly labeled offline proposal from
the frozen crossover and account limits. The strict response accepts only
uppercase `BUY`, `SELL`, or `HOLD`, a bounded integer quantity, and a nonblank
explanation; extra fields and coercions are rejected. BUY/SELL require the frozen
configured order quantity (1–1,000,000 whole shares), the corresponding Python
crossover, and sufficient snapshot cash/position. HOLD requires quantity zero
and means no proposed trade, whether flat or invested.

Backend facts and validation results are separate from the provider's claim.
Snapshot expiry is 180 seconds of creation-clock time. Expiry, a backward clock,
cash/position/order changes, or replay advancement rejects analysis both before
and after awaiting the model. Live-account candle age is independently rechecked
against 180 seconds at both checks; replay uses its frozen historical market clock.
Provider deadlines are bounded to 0.05–30 seconds;
timeout, unavailable service and malformed output receive separate saved states.
Even a valid result remains ineligible for execution: Stage 1 has no order-submit
call and never writes balances, fills or P&L.

`AI_DECISION_PROVIDER=mock` needs no credentials. Selecting `openai` constructs a
disabled adapter with backend-only model, timeout and optional key settings. Its
planned endpoint is the instructor's `/v1/decisions`; this milestone contains no
HTTP implementation or live-request enable switch. Existing HTTPX can support a
future adapter without immediately adding an SDK. No dependency was installed.

### Verification boundary

Backend verification uses deterministic provider replies and failures, injected
clocks, and disposable SQLite databases. Assertions compare observation and
simulated-account records before and after snapshot/decision requests, check
that revisions leave stored context unchanged, and reopen evidence after restart.
Live provider, image and microphone verification remain separate future checks;
mock results must never be described as actual model responses. Later reviewed
automation must revalidate eligibility inside the shared paper-fill transaction,
link decisions to outcomes, deduplicate completed candles across restarts, and
invalidate pending replies when Stop is requested.

## Part 4.3 Stage 2 · Frozen vision and grounded chat

### Workstation capture

`DecisionWorkspace.vue` loads the immutable Stage 1 snapshot and renders its
saved candles/metadata and SMA points in a separate instance of the existing
`MarketChart.vue`. It does not capture the continuously changing live chart or
the entire page. Live updates and timeframe changes cannot silently replace the
selected snapshot. A saved decision can be loaded with its matching context.

`MarketChart.captureSnapshot()` requires snapshot mode and exact timeframe,
candle/OHLCV, completion and SMA matches. It renders the series, fits the frozen
range, waits two animation frames, then rechecks the match before and after
`takeScreenshot()`. A changed bar, a future/forming candle, inconsistent cutoff
or mismatched indicator prevents capture. The actual canvas export is composed
with visible symbol/timeframe, snapshot cutoff and completed-candle labels, plus
TradingView attribution. `chartCapture.js` embeds a CRC-valid PNG `tEXt` chunk
named `TradingDashboardSnapshot`; it records the snapshot ID, symbol, timeframe,
`as_of` and selected candle timestamp. The submitted PNG preview remains visible.

`POST /api/vision` reads the original snapshot from SQLite, validates the PNG and
matching metadata, and passes both the image data URL and a detached copy of the
frozen context to the injected vision provider. Readability/dimension/size limits
are documented in [the schema design](design.md#part-43-stage-2-chart-and-chat-audit-evidence).
Provider output must contain exactly the named action, crossover, evidence and
interpretation fields. Python compares the crossover with the saved calculation
and checks the proposed action against the snapshot's configured size and
account rules. Unreadable/insufficient evidence, conflicts, malformed responses,
missing snapshots and unavailable/timed-out providers retain explicit states.
Every result remains `read_only: true`, `execution_eligible: false`.

### Grounded chat

`POST /api/chat` uses the same saved snapshot, with optional matching saved
decision/vision references. It does not fetch a new quote, ask a model to update
the account, or execute instructions embedded in a question. Its context contains
snapshot identity/cutoff, saved observation count and latest five original
receipt records, Python SMA/crossover, frozen paper orders and P&L, and any
selected decision/analysis.

The text-provider response uses a strict topic key, evidence references and
separately labeled interpretation. Python validates the references against the
selected context, generates the factual answer from saved values, and reports
insufficient evidence for unsupported questions or trade commands. This bounds
the assistant to deterministic evidence topics rather than trusting arbitrary
model-generated financial claims. The UI separates verified facts and grounded
answers from provider interpretations, and displays failed requests explicitly.

Image/chat are historical research operations: they may inspect an expired saved
snapshot. Their responses label the context as saved evidence, not a current
quote or execution authorization. This does not relax Stage 1's freshness checks
for a new decision proposal. The existing manual paper controls retain their
separate operation; the AI panel has no execution endpoint.

### Provider and verification boundary

`AI_TEXT_PROVIDER` and `AI_VISION_PROVIDER` default independently to `mock`.
Each has its own model, timeout and backend-only optional key settings. The
prepared OpenAI adapters remain hard-disabled with no HTTP implementation.
No live or paid provider calls occur. The text mock is keyword/topic selection
plus evidence templates; the vision mock receives chart pixels but echoes saved
Python facts and performs no visual recognition. Neither is evidence of actual
model accuracy. Image metadata can be forged by an arbitrary client and is not
a cryptographic attestation of pixel contents.

Unit/API tests use isolated SQLite and deterministic providers. Frontend tests
exercise snapshot/capture matching, data changes during capture, stale response
guards, displayed facts and failure states. The separate browser command is
`backend/.venv/bin/python scripts/smoke.py --scenario stage2`; it uses real Vue,
Lightweight Charts pixels and FastAPI routes against a disposable fixture,
while Yahoo and model connections remain mocked. It retains PNG/SQLite
comparisons and screenshots, verifies unchanged trading records and saved
database fingerprints, and tears down its own processes. Live text/vision
verification remains separate and pending. Voice, agent review and automation
are outside Stage 2.

## Part 4.3 Stage 3 · Independent review

### Roles and frozen evidence

An analyst decision and an independent review are separate bounded provider
invocations. The reviewer receives the original immutable snapshot, actual saved
analyst action/quantity/explanation, review clock and current simulated-account
comparison state. With selected chart evidence, it receives the exact retained
PNG and the analyst's named vision answers. The reviewer is passed detached
copies; it cannot mutate stored context or balances.

`MockReviewerProvider` implements independent checks rather than calling the
analyst validator. It examines completed coverage, SMA direction, configured
whole-share quantity, cash, positions, clocks and matching evidence. Reviewer
output has a strict verdict/reason, explanation and echoed snapshot, decision,
action and quantity. Changed identities, contradictions, coercions or unsupported
actions fail validation. Its default identity is `mock-reviewer` /
`independent-rules-v1`; this verifies offline mechanics, not live AI judgment.

### Python authority

Python separately validates the canonical snapshot digest, supported AAPL/raw
source/timeframe, account fields, completed history, full active interval
coverage, recomputed SMA points/crossover and observation receipt boundaries.
The saved raw analyst output must match its recorded proposal and evidence
reference. Stage 1 account/quantity rules and freshness checks run again before
and after the reviewer await. Current cash, shares, orders or replay-cursor
changes invalidate the frozen account context.

Optional vision evidence must belong to the same snapshot, have valid matching
action/crossover/evidence answers, and retain a decodable PNG whose digest and
metadata match the saved analysis. Invalid supporting context is rejected before
calling the reviewer. A well-formed unsafe proposal can still be shown to the
independent role so the final Python rejection remains visible even when both
mock agents agree. An approving reviewer never overrides a Python error.

An independent veto rejects an otherwise valid proposal without falsely listing
that veto as a Python calculation error. The UI displays the analyst, reviewer
interpretation, Python result, recorded timestamps and final outcome separately.
An audited `invalid_decision` analyst proposal can be inspected; malformed
non-proposals are not admitted as reviewable BUY/SELL/HOLD actions.

### Claims, retries and restart

`POST /api/reviews` takes `{decision_id, vision_id?}`. One durable claim binds the
decision to its review attempt before any provider await. Identical requests
reuse the completed audit, including cached failure status, with no extra call.
Changed evidence or a simultaneous request returns 409. A fresh attempt needs a
new analyst decision; no unbounded provider retry loop exists.

The single-worker lifespan recovers unfinished claims as interrupted/rejected.
Provider receipt is unverified for an interrupted call; it is not repeated. A
late reply loses to an already committed interruption. Multiple Uvicorn workers
are outside the current coordination design and must not be used.

GET routes retrieve a review by ID or analyst decision. Existing decision GET
adds its completed review; pending claims remain explicit 409 responses through
the review routes. `POST /api/decisions` supports optional `review=true` for one
analyst call followed by review. Requests without it remain analyst-only. The
combined endpoint creates a new analyst record on each POST; retries of a known
review must use the stable decision ID instead.

### Read-only and provider boundaries

Review writes only claim/audit evidence. It never calls the shared order
execution function or changes cash, positions, fills or P&L. Every result stays
`read_only=true`, `execution_eligible=false`. A cached approval describes its
recorded check time, not current eligibility. Future automation must revalidate
freshness/account state inside the actual simulated-execution transaction.

`AI_REVIEWER_PROVIDER=mock` is independent of the analyst/text/vision settings.
The prepared `openai` selection uses optional backend-only model/key settings
and a 0.05–30-second timeout, but contains no HTTP implementation. Live calls
remain disabled. Existing PNG provenance limitations remain: metadata is not a
cryptographic attestation, and the vision mock does not recognize pixels.

The Stage 3 browser scenario uses the real UI, chart export, routes, reviewer
coordination and SQLite with deterministic role doubles. It exercises approval,
veto, an agreed unsafe purchase rejected by Python, canonical retries, provider
failure, malformed output, late revisions and review reload without trading.
All fixture controls remain in backend tests. See
[Stage 3 verification](verification.md#part-43-stage-3--independent-agent-review).

## Part 4.3 Stage 4 · Automated simulated trading

An explicit Start creates one durable running configuration per simulated
account. The worker scans completed raw-observation candles every 0.5 seconds.
It records the latest completed boundary at Start, so old visible history cannot
trigger a new trade. Only intervals ending after the run's initial market clock
are eligible. Catch-up intervals older than the newest completed candle are
saved as skips instead of being evaluated with a newer snapshot. Completion
still means the regular-session interval elapsed, not guaranteed data coverage.

The durable claim key is account + versioned SMA periods + symbol + timeframe +
candle timestamp. Revisions, reconnects, repeated Start/analyze requests and
backend restarts cannot create another step for that key. A failed/skipped step
is terminal for that key. Identical Start request IDs reuse their saved run;
changed settings under the same ID conflict. An already running account accepts
only matching configuration; Stop is required to reconfigure.

### Frozen evidence and independent roles

The claim freezes the same completed-candle/SMA/raw-prefix/account snapshot used
by Stage 1. Buy/sell sizing is frozen with it. The Vue bot panel renders the
actual workstation chart with that snapshot alone, validates its data and cutoff
and exports its PNG automatically. It does not capture the independently moving
live chart. The browser posts one capture per step; a missing image expires after
30 seconds. Both timeout and explicit capture failures are terminal audit skips.

The pipeline is: saved PNG and vision audit → analyst proposal → independent
review → Python queue validation → existing paper order. Each role uses the same
snapshot and saved evidence. BUY must match an upward crossover, SELL a downward
crossover. HOLD, disagreement, reviewer veto, malformed output, timeout,
unavailable service, stale context and unsafe account/quantity state cannot
queue an order. Positive whole-share sizing is configured; `sell_all` maps a
supported SELL to the snapshot's full position rather than inventing a new AI
action. Zero holdings cannot produce a sale. Model explanations remain untrusted
interpretations, separate from calculated facts.

Each await is followed by an active-run/generation check. Stage 1–3 routes remain
read-only, and their saved approvals keep `execution_eligible=false`; Stage 4
uses those immutable audits as evidence and performs its own transaction checks.
Default mocks and hard-disabled real adapters are unchanged. No network model
calls or brokerage connection have been added.

### Queue, next price and transactional accounting

`BotExecution.enqueue` validates evidence IDs/digests, action, SMA agreement,
quantity, current cash/shares and pending orders in the queue transaction. A
deterministic paper request UUID derived from the step prevents duplicate orders.
The live queued boundary is the latest committed raw-arrival sequence, so an
already observed price cannot fill a newly approved order. A replay account
uses its cursor, never the saved tape's future maximum.

Only a later eligible inserted AAPL Yahoo raw observation can fill: it must be
after the queue boundary and from the next interval or later. Duplicate,
correction, late or already-known events do not become a second fill. Live
source/receipt times cannot be in the future and receipt must follow the frozen
cutoff. Replay permits tied receipt timestamps when durable arrival order proves
the observation is later; it never reads past the replay cursor for decisions.

The shared `execute_paper_order` function handles bot and manual orders. Its bot
guard rechecks immutable analyst/reviewer/image evidence, action/quantity,
freshness, current account state and Stop generation inside the same transaction
that records the fill. Ineligible observations defer a pending order; invalid
account/evidence/Stop state rejects it. Existing price/cash checks reject a BUY
that becomes unaffordable at the execution price. Cash, shares, weighted-average
cost, P&L and linked bot outcome are committed atomically. Successful fills are
full, simulated, whole-share fills with zero fees/slippage; no short sales.

### Stop, expiration and recovery

Stop first saves stopped state and advances the generation, then rejects linked
pending orders and marks waiting/in-flight steps skipped. Late model output may
be retained as ignored evidence but cannot queue an order. The same SQLite write
lock serializes Stop with fills: an already committed fill is not reversed, and
no bot fill is allowed after Stop commits. Manual pending orders are preserved.

Snapshot TTL and maximum live-candle age remain 180 seconds. The worker rejects
expired pending bot orders even without another quote. Cancelling an analysis
task records an interruption; no uncertain model attempt is automatically
repeated. Backend shutdown/restart stops all unfinished runs and pending bot
orders. Existing fills remain, and the user must explicitly Start again.

### UI, tests and limits

The Vue panel polls status, captures the pending frozen chart, shows run state,
latest analyst/reviewer/Python result, recent candle reasons, account orders and
P&L. Stop stays usable while a model request is pending. A local Stop latch blocks
new captures if the Stop response is uncertain; the backend's committed state
remains authoritative. Reopening/reconnecting the panel does not Start a run.
Changing account view does not implicitly stop the server run; use Stop first.

One backend worker and an open dashboard are required for this implementation.
Without a browser, newly discovered steps time out instead of trading without
chart evidence. This is a supervised local simulator, not a deployed unattended
trading service. Vision provenance has Stage 2's metadata/attestation limits,
and deterministic mocks do not verify live model quality or profitable strategy
behavior. Voice remains unimplemented. See [verification](verification.md#part-43-stage-4--automated-simulated-trading)
and [Stage 4 evidence](evidence/part4-3/stage4/README.md).

## Part 4.3 Stage 5 · Read-only voice

Stage 5 implements instructor Prompt 13's selected-record voice flow while
deferring its live microphone/provider verification under the owner's no-call
instruction. Official OpenAI documentation was checked December 3, 2026:
[WebRTC](https://developers.openai.com/api/docs/guides/voice-webrtc),
[GPT-Live](https://developers.openai.com/api/docs/guides/live),
[session events](https://developers.openai.com/api/docs/guides/live-conversations)
and [delegation](https://developers.openai.com/api/docs/guides/live-delegation).

### Context and authority

The selected snapshot ID and optional analyst decision ID are the only evidence
selectors accepted from Vue. Python checks snapshot digest/symbol and requires
the analyst/reviewer to belong to that snapshot. A past execution-expired
snapshot is valid read-only discussion context. One transaction captures its
facts and recorded paper activity; market cutoff and account-capture cutoff
remain distinct. The voice session keeps that copy, including missing evidence
and bounded order/fill history, through follow-up questions.

Python-calculated SMA/account facts are labeled verified; analyst/reviewer
explanations and spoken model captions are interpretations. Mock answers are
deterministic templates from frozen evidence and refuse action requests. The
prepared live prompt limits answers to this record and names missing evidence.
Prompting cannot guarantee factual speech; live answers need separate evaluation.

Voice never references a paper-trading writer, exposes a function dispatcher or
calls the bot. The live Responses delegate has `tools=[]` and `tool_choice=none`.
Neither spoken requests nor model events can invoke an order endpoint. Existing
Decision/Vision/Chat/Review and explicitly started Bot behavior stays separate.

### Supported WebRTC flow

The browser first reads backend mode configuration. Default mock mode opens no
microphone, peer or provider; its text simulation is clearly labeled. Only a
separately enabled OpenAI mode requests microphone access after the user's Start.
It creates a peer and `oai-events` channel before the offer, adds audio tracks,
sets its local description and waits for ICE gathering. FastAPI receives the
offer plus saved evidence IDs, freezes context and exchanges server-side JSON
at `POST https://api.openai.com/v1/live/sessions`.

The prepared configuration uses `gpt-live-1.1`, with the guide's
`gpt-5.6-terra` Responses backend, no tools and no provider session storage.
The request contains `session` configuration and `transport:{type:"webrtc",sdp}`.
The server allowlists the returned opaque session ID and SDP answer. No standard
or ephemeral API key goes to Vue. Existing `httpx` performs the exchange without
new dependencies; redirects, errors and oversized responses fail closed.

Vue sets the remote answer and waits for `session.started`. It does not send
`session.start`. Microphone and generated speech use media tracks; transcript
events are `session.input_transcript.delta` / `session.output_transcript.delta`
with millisecond offsets. Fragments append without invented turn boundaries.
Unknown tool/function events are inert. Autoplay failure exposes a user-operated
play control. The browser never prints raw events/provider errors.

### Lifecycle and limits

A UUID reserved before startup makes Stop effective even while microphone
permission or provider exchange is pending. Local Stop immediately releases
microphone input and playback, requests `session.close` when possible, and
performs bounded peer/channel/timer cleanup. Context changes, unmount, network
loss, denied permission and startup failure follow the same path. A late
permission result has its tracks stopped; a late server response loses to the
Stop tombstone. No automatic reconnect can reopen the microphone.

The UI reports acknowledged `session.closed` separately from forced local
closure. The local backend Stop record does not claim remote finalization.
Five-minute application expiry is enforced in the browser and on local session
reads/questions; it is not a remote kill switch. Restart interrupts local sessions
and requires explicit Start. Live remote expiry/closure/billing needs verification
and a provider watchdog before unattended/public use. Authentication/deployment
remains outside this localhost milestone.

`VOICE_PROVIDER=mock` and `VOICE_LIVE_ENABLED=false` remain defaults. Both explicit
provider selection and enable flag plus backend key would be required for an
approved live run; no local private environment was changed in Stage 5. Earlier
real analyst/text/vision/reviewer adapters remain disabled. Tests inject the
provider transport and browser media APIs, not a real microphone or model.

## Part 4.3 Stage 6A · Guarded provider verification

The real-role factories accept one injected shared verification guard and an
optional HTTP client for offline tests. Without an enabled gate they retain the
disabled implementation; mock defaults are unchanged. Enabled role adapters use
`POST /v1/decisions`, `gpt-6-luna`, user `input_json` and named choice questions.
Vision/reviewer image evidence uses the exact saved PNG in the same message.
Analyst action, reviewer reason, chat topic and three vision categories are
validated by exact name/type/allowed value. Python derives quantities, identities,
references and factual prose. Refusal/missing/duplicate/extra/malformed answers
cannot become a validated proposal. No arbitrary provider envelope reaches audit
or Vue. Existing validation after each await remains unchanged.

The guard persists four nonvoice attempts per explicit run UUID, one concurrent
lease globally, one voice creation and conservative monetary reservations.
Timeout/cancellation consumes an attempt; no transport automatically retries.
Verification mode disables feeds and stops/refuses bot execution at Start,
discovery, enqueue and fill boundaries. It requires a separate SQLite path.
Read-only provider results still cannot authorize an order.

The token safeguards reflect the actual API contract: Decisions exposes no
numeric output-token cap. Fixed category counts, a 64 KiB reply limit and strict
reported usage <=256 bound accepted output. A 131,072-unit UTF-8/image allowance
bounds admitted payloads but is not exact provider tokenization. Unexpected
usage fails closed and keeps the cost reservation. These checks cannot retroactively
undo provider charges; enforced account spending limits remain a prerequisite.

For voice, the backend preserves the remote opaque ID, attaches to the documented
`/v1/live/sessions/{id}/attach` sideband and supervises its lifetime before
returning the SDP answer. A monotonic deadline closes at 60 seconds independent
of replay clock. Three delegation starts trigger close; duplicate IDs do not
consume another slot. Stop/cancellation retains late session IDs for cleanup.
Errors, control-event limits, attachment loss and shutdown attempt `session.close`.
Only `session.closed` is proof of closure; failure retains an active unknown-cost
lease. Reflected audio/transcripts are dropped; only bounded duration metadata
is audited. Delegated Responses have a supported 256-token output cap, no tools
and no execution dispatcher. Duration/cost estimates do not establish billing
accuracy or spoken factuality. All network behavior was verified with doubles.

Official contracts checked December 3, 2026:
[Decisions reference](https://developers.openai.com/api/reference/resources/decisions/methods/create),
[Live server controls](https://developers.openai.com/api/docs/guides/voice-server-controls),
[delegation](https://developers.openai.com/api/docs/guides/live-delegation).

# Official prompt verification

Earlier sections preserve each stage's results and limitations at that time.
Prompt 06 added raw recording, Prompt 07 added one-minute calculation, and the
final Prompt 07A section documents calendar-aware higher-timeframe history. Later additions do not
retroactively change earlier evidence.

## Prompt 05 — Yahoo Finance upstream WebSocket

Scope: bounded AAPL subscription only. No Prompt 06–09 implementation, database
recording, candle aggregation, or frontend integration is included. The existing
FastAPI dashboard continues to use its HTTP polling fallback unchanged.

## Environment, approval, and installation

The owner explicitly approved `yfinance==0.2.66` in the existing `backend/.venv`.
The interpreter is Python 3.9.6 on macOS ARM64. Before installation, yfinance was
absent; websockets 15.0.1 was already installed. The chosen release supports
Python 3.9 and supplies `AsyncWebSocket`. No new interpreter or environment was
created. No paid API, Yahoo account, or credentials were used.

Actual installation command, from the repository root:

```sh
backend/.venv/bin/python -m pip install -r backend/requirements.txt 'yfinance==0.2.66'
```

Installation succeeded. Import verification confirmed yfinance 0.2.66,
`yfinance.AsyncWebSocket`, and websockets 15.0.1 in that interpreter.
`backend/.venv/bin/python -m pip check` reported no broken requirements.
Resolved dependencies are retained in
`docs/evidence/part4-1/prompt05/installed-dependencies.txt`.
The direct yfinance requirement is pinned in `backend/requirements.txt`.

## Command and expected outcome

```sh
backend/.venv/bin/python -m backend.app.services.yahoo_stream \
  --symbol AAPL --timeout 60 \
  --output docs/evidence/part4-1/prompt05/aapl-subscription.json
```

The module opens yfinance's upstream connection and sends the AAPL subscription.
`subscription_sent` means sent, not a provider acknowledgement. It stops at the
first valid matching quote or the deadline (connection plus receipt share that
60-second budget). Cleanup has separate finite waits of up to five seconds each.
The CLI permits deadlines greater than zero and no longer than 120 seconds.
A missing quote, failed connection, or cleanup failure produces exit code 1;
a valid received quote with successful cleanup produces exit code 0.
A connection without a quote is explicitly receipt-unverified. Invalid messages
are counted and ignored rather than converted to market data.

## Actual observed result

The corrected run completed with **exit code 0** in **0.997 seconds**,
including cleanup. A genuine AAPL quote was received from
`wss://streamer.finance.yahoo.com/?version=2` through `yfinance.AsyncWebSocket`.
This was an actual network subscription, not a test fixture or chart-data poll.

| Field | Observed value |
| --- | --- |
| Connection opened, UTC | `2026-11-10T18:55:24.188424+00:00` |
| Symbol | `AAPL` |
| Price | `348.15` |
| Raw source timestamp | `1794336923000` |
| Source time, UTC | `2026-11-10T18:55:23+00:00` |
| Backend receipt time, UTC | `2026-11-10T18:55:24.992964+00:00` |
| Receipt minus source time | `1.992964` seconds |
| `day_volume` | `15781629` |
| `last_size` | `91` |
| Exchange field | `NMS` |
| Raw market-hours field | `1` |
| Cleanup | No error |

The full decoded source message and normalized fields are preserved in
`docs/evidence/part4-1/prompt05/aapl-subscription.json`; console output is in
`aapl-subscription.log`. The file also records the command, environment, timestamps,
subscription flags, and outcome. This verifies receipt of this quote, not every
trade, exchange completeness, guaranteed latency, or an indefinitely running feed.

## Timestamp and volume interpretation

- Yahoo's `time` was delivered as a protobuf int64 represented by a JSON string.
  It is Unix epoch **milliseconds**. Dividing the raw value by 1,000 produces the
  source UTC time above. The magnitude and contemporaneous receipt validate that
  interpretation; treating it as seconds would produce an invalid calendar date.
- Backend receipt is captured with a timezone-aware UTC clock at message-handler
  entry, before validation/conversion. It is distinct from source time. The raw
  source value is retained. The measured difference is observation age at receipt,
  not a certified measurement of exchange/network delay.
- `day_volume` is Yahoo's reported **cumulative day/session share-volume counter**,
  not the volume of this quote or a newly formed one-minute candle. It must not be
  summed across quote updates. Baselines, counter resets, deltas, and late-event
  handling belong to later prompts and are not implemented here.
- `last_size` is the reported last-trade size, not the cumulative counter. A quote
  update is not proof of a unique trade; summing repeated last sizes would also be
  unsafe. Missing volume fields remain absent, never silently zero-filled.
- The stream timestamp and volume fields are defined in the
  [pinned yfinance pricing schema](https://github.com/ranaroussi/yfinance/blob/0.2.66/yfinance/pricing.proto).
  The interpretation of timestamp units is additionally checked against the actual
  captured payload. See the
  [WebSocket client documentation](https://ranaroussi.github.io/yfinance/reference/yfinance.websocket.html).

## Tests, initial issue, and limits

```sh
backend/.venv/bin/python -m pytest backend/tests -q
```

Final result: **75 passed in 0.35 seconds**. The 17 new tests cover quote validation,
timestamps, cumulative/missing volume, stale labeling, successful receipt,
connection failure, no-message deadline, connection deadline, timeout validation,
and cancellation-before-close cleanup. Synthetic quotes are confined to tests.
The existing 58 backend tests, including polling behavior, also passed.
Raw output is retained in `docs/evidence/part4-1/prompt05/backend-tests.txt`.

The initial real attempt received a genuine quote, but its listener shutdown
stalled and was manually interrupted. That attempt's output is retained as
`initial-attempt.log`. Inspection of yfinance 0.2.66's listener showed that closing
the transport before cancelling the listener can loop on clean socket closure.
The check now cancels the listener before closing the transport. A regression
test verifies the cleanup order; the corrected real run completed in 0.997 seconds
with no cleanup error. No unresolved failure was observed in the final tests/run.

This evidence is limited to Prompt 05. The streaming check is callable from the
backend Python environment, but it does not replace the production dashboard's
polling worker or connect raw quotes to SQLite/charts. No other prompt is claimed
complete. Future checks during closed markets may produce no quote; those runs
must retain the connection flags and mark live receipt unverified.


## Official Prompt 06 — recording verification

Scope: raw decoded Yahoo quote recording and receipt journal only. No Prompt 07
candle formation, cumulative-volume arithmetic, higher-timeframe logic or Prompt
09 replay is implemented. The normal polling/dashboard paths remain intact.

### Commands and disposable database

```sh
# Automatic initialization and a bounded real capture into a separate file:
backend/.venv/bin/python -m backend.app.services.yahoo_stream \
  --symbol AAPL --timeout 60 --max-quotes 3 \
  --database /tmp/prompt06-capture.sqlite3 --output /tmp/prompt06-capture.json

# Repeatable constructed-data verification; creates its own disposable database:
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_raw_recording.py \
  docs/evidence/part4-1/prompt06

# All backend tests (mocked network; no new paid services/dependencies):
backend/.venv/bin/python -m pytest backend/tests -q
```

Default application/receiver path and the explicit initialization command are
recorded in README.md. Both normal FastAPI startup and the capture CLI initialize
the additive tables automatically. Existing candle rows are not migrated/replaced.

Actual constructed-data database path: `/var/folders/20/7d6ym4q54q907m_10zpjv1zw0000gn/T/prompt06-test-2guj86fj/disposable.sqlite3`.
The path is disposable; full expected/observed results and stored rows are retained
in `docs/evidence/part4-1/prompt06/disposable-recording.json` and `.txt`.
All input in that scenario is explicitly labeled **CONSTRUCTED TEST DATA**.

### Expected versus observed constructed inputs

| Case | Expected | Observed |
| --- | --- | --- |
| Original A then exact repeat A | One payload version; two receipts | Observation 1 reused at arrivals 1 and 2; second marked duplicate |
| Changed B at A's source time | Independent message, not an assumed correction | Observation 2, revision 0, no predecessor |
| Older C delivered after B | Later arrival sequence; older source timestamp | Observation 3 at arrival 4; original source time retained |
| Explicit TEST correction to B | Retain B; append linked version | Observation 4, revision 1, supersedes observation 2 |
| Repeat that correction | No new payload version; trace receipt | Arrival 6 points to observation 4, marked duplicate |
| Backend stopped; new interpreter starts FastAPI | All stored fields unchanged | Exact pre-restart journal equality confirmed |
| Another A after restart | Continue sequence, suppress repeated payload | Arrival 7, duplicate observation 1 |
| Integrity | SQLite integrity check succeeds | `ok` |

Observed durable rows before restart:

| Arrival | Observation | Source milliseconds | Price (TEST DATA) | Disposition | Revision | Supersedes |
| --- | --- | --- | --- | --- | --- | --- |
| 1 | 1 | 1794322800000 | 100 | inserted | 0 | — |
| 2 | 1 | 1794322800000 | 100 | duplicate | 0 | — |
| 3 | 2 | 1794322800000 | 101 | inserted | 0 | — |
| 4 | 3 | 1794322740000 | 99 | inserted | 0 | — |
| 5 | 4 | 1794322800000 | 102 | revision | 1 | 2 |
| 6 | 4 | 1794322800000 | 102 | duplicate | 1 | 2 |

There were **4 distinct stored versions and 6 receipts** before restart. The
new backend process reopened the same file with polling disabled, verified the
same rows, and appended receipt **7** without creating another version. Full
payloads, evidence, original source fields and all receipt timestamps are included
in the JSON artifact. The first backend lifespan was closed before the second
interpreter/process initialized a fresh FastAPI application.

Duplicates use canonical decoded JSON equality, source/ticker, and correction
context, not source time alone. JSON key ordering is ignored; source field types
and values are retained. A reader can traverse `arrival_sequence`, skip duplicate
receipts for processing, and apply explicitly linked revisions as replacements.
Different same-timestamp messages without proof remain independent observations.
The correction evidence used here was constructed; it is **not** a claim of an
actual Yahoo correction. The current adapter supplies no correction target.

### Genuine Yahoo recording check

The real WebSocket check opened a connection, received **3** valid AAPL
messages, and durably recorded arrival sequences **1, 2, 3** in
`/private/tmp/trading-dashboard-prompt06.1bVsb9/market.sqlite3`. It completed in
**3.303 seconds**, with capture target reached, no persistence error,
and no cleanup error. The first genuine quote price was **348.235**;
its source time was `2026-11-10T19:02:26+00:00` and handler receipt was
`2026-11-10T19:02:28.228322+00:00`.

A separate backend interpreter then reopened the file with external polling
disabled. It found all three journal rows, confirmed the first stored source
payload exactly equals the captured decoded Yahoo message, and confirmed the
receipt timestamp matches. Real rows (not constructed prices):

| Arrival | Observation | Source milliseconds | Price | Reported cumulative day volume |
| --- | --- | --- | --- | --- |
| 1 | 1 | 1794337346000 | 348.235 | 15947999 |
| 2 | 2 | 1794337346000 | 348.235 | 15948008 |
| 3 | 3 | 1794337349000 | 348.235 | 15948151 |

Artifacts: `live-recording.json`, `live-recording.log`, and
`live-database-check.json`, under `docs/evidence/part4-1/prompt06/`.
The source timestamp remains epoch milliseconds; reported day volume is retained
without converting it into per-trade/candle volume. No exchange-latency or
complete-trade-coverage guarantee is inferred from these messages.

### Automated results and remaining boundaries

Final backend suite: **96 passed in 0.68 seconds**, zero failures. Raw output and
JUnit results are retained as `prompt06/backend-tests.txt` and `backend-junit.xml`.
The 21 new recorder tests cover duplicate traceability, same-time independence,
explicit correction chains/reversions, late arrivals, equal/backward receipt
clocks, concurrent deduplication, process restart/continued sequencing, legacy
candle-schema preservation, malformed data, receiver integration and persistence
failure reporting. Existing polling and Prompt 05 checks also pass. Frontend code
was not changed, so frontend tests/build were not rerun for this backend-only step.

An initial integration assertion expected three callbacks from the original
one-quote verifier and failed. The recorder worked for callbacks accepted before
shutdown. An explicit bounded `--max-quotes` target and post-target callback guard
were added; the integration check and complete final suite now pass. The three
real receipts above verify the final behavior rather than that initial assertion.

SQLite recording is synchronous within the sequential callback so a cancelled
capture does not leave an untracked write running in a worker thread. A lock may
wait up to the existing 10-second busy timeout; this can extend the network
capture deadline. A partial capture is retained and reported separately from a
complete target; persistence failure gives a non-success outcome.

Remaining: Prompt 07 must calculate candles/volume from these observations;
Prompt 09 must consume this journal in arrival order. Neither is implemented.
The existing FastAPI background worker still serves polled candle history; raw
recording runs while the bounded upstream receiver is active. This is not an
always-on new streaming daemon. Invalid/control messages are ignored and counted,
not inserted as accepted market observations. No database recording can establish
a Yahoo correction relationship that the source itself does not identify.


## Official Prompt 07 — one-minute candle verification

Scope: one-minute Python calculation from saved raw observations only. No Prompt
07A higher timeframes, new chart delivery, or replay player. All instructor example
prices below are **CONSTRUCTED TEST DATA**, confined to test/evidence code.

### Exact official input and expected result

Times are UTC on November 9, 2026; volume is the running session total:

| Source time | Price (TEST DATA) | Cumulative volume |
| --- | --- | --- |
| 14:59:59 | 99 | 1000 |
| 15:00:05 | 100 | 1004 |
| 15:00:20 | 103 | 1009 |
| 15:00:50 | 101 | 1011 |

Expected candle: `timestamp=2026-11-09T15:00:00Z`, open 100, high 103, low 100,
close 101, volume **11**. Baseline is the preceding observation's 1000; differences
are 4 + 5 + 2, not the sum of cumulative counters. The 14:59 baseline observation
also forms its own earlier candle with unknown volume; it is not included in the
15:00 OHLC prices.

### Measured comparisons

| Scenario / calculation time UTC | Expected | Observed |
| --- | --- | --- |
| All four receipts available; 15:00:59 | 100 / 103 / 100 / 101 / 11; forming | Exact match; `is_complete=false` |
| Same saved records; 15:01:00 | Same OHLCV; complete | Exact match; `is_complete=true` |
| Middle source observation not yet received; 15:01:00 | 100 / 101 / 100 / 101 / 11 | Exact match |
| Middle source 15:00:20 arrives at 15:01:10; calculate at 15:01:11 | 100 / 103 / 100 / 101 / 11; complete | Exact match; high revised, volume not double-counted |
| No preceding cumulative baseline | Volume unknown | `volume=null`, missing baseline reason |
| Counter decreases from 1004 to 3 | Affected minute volume unknown | `volume=null`, reset/regression reason |
| Unchanged counter with valid baseline | Known zero | `volume=0`, volume status known |
| Repeated calculation | Same result; no journal changes | Exact equality; source journal unchanged |

Before the late message arrives, total volume is already inferable from cumulative
endpoints but the missing price high is not. This is not treated as full trade
coverage. Recomputing an earlier as-of time after the late record was saved still
returns the earlier state, without leaking that later receipt.

Actual candle payload before completion:

```json
{
  "timestamp": "2026-11-09T15:00:00Z",
  "open": 100,
  "high": 103,
  "low": 100,
  "close": 101,
  "volume": 11
}
```

Completion and volume status are separate metadata rather than extra candle
fields. The same six-field payload appears after completion, with complete state
in metadata. Completion means interval elapsed, not immutable/final or full coverage.

### Reproduction and evidence

```sh
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_minute_candles.py \
  docs/evidence/part4-1/prompt07

backend/.venv/bin/python -m backend.app.services.minute_candles \
  --database /path/to/the/generated/candles.sqlite3 \
  --as-of 2026-11-09T15:01:00Z --output /tmp/prompt07-candles.json

backend/.venv/bin/python -m pytest backend/tests -q
```

The actual disposable exact-example database was `/var/folders/20/7d6ym4q54q907m_10zpjv1zw0000gn/T/prompt07-test-jvdjf6c8/candles.sqlite3`.
Separate temporary files hold late-arrival, missing-baseline and reset inputs.
Full expected/observed objects, per-candle metadata and input receipts are in
`docs/evidence/part4-1/prompt07/instructor-example.json`; console output is in
`instructor-example.txt`. The calculator CLI was also invoked against that saved
database and matched the expected candle exactly (`cli-calculation.json/.txt`).
Source rows were unchanged by the calculations; no raw or polling-history table
was written by the calculator.

Final automated result: **121 passed in 0.79 seconds**, zero failures. The 25
new calculation tests cover exact instructor output, forming/completion boundaries,
late source-order open/close, duplicate receipts, identified corrections and their
next-minute volume effects, missing/invalid baselines, counter resets/recovery,
known zero, same-timestamp ambiguity/tie-breaking, gaps, New York date partition,
read-only repeatability/reopen, empty input, validation, receipt-clock regression,
and corrections that move source time between minutes. Existing 96 backend tests
also passed, preserving polling, candle history, recording and subscription behavior.
Raw test output and JUnit are retained in `prompt07/backend-tests.txt` and
`backend-junit.xml`. No frontend files changed, so frontend tests/build were not
rerun for this backend calculation change. No dependencies were installed.

### Genuine saved observations, separate from the constructed example

The existing Prompt 06 disposable database was still available, so the calculator
was also run read-only against those three genuine saved Yahoo observations. It
returned the 19:02 UTC candle on November 10 with O/H/L/C all **348.235**, three
effective observations, and **volume null**. No pre-minute baseline was captured,
and different cumulative counters shared the same source timestamp; both reasons
are reported instead of inventing a volume. This is saved historical source data,
not a new live-feed test. Exact output and command are retained in
`prompt07/saved-yahoo-calculation.json/.txt`. No Yahoo network request was made in
this step. The instructor's synthetic OHLCV example is not labeled genuine data.

### Rules and remaining scope

Source times determine OHLC order; arrival sequence is only a stable tie-break
where source timestamps coincide. Corrections retain the predecessor's original
tie position and replace it at receipt time. Cumulative volume is conservatively
unknown for absent/invalid counters, reset/regression, conflicting same-time
counters, missing-minute gaps, or invalid session baselines. Reliable subsequent
observations can establish a baseline for later minutes; partial totals are never
presented as a complete known minute volume. Volume is derived from observed
counter changes, not a guarantee of every exchange trade.

The calculator uses an as-of arrival prefix, so later receipts/corrections do not
change earlier snapshots, even when receipt clocks move backward. This prepares
calculation for later integration but is not a Prompt 09 timed replay mechanism.
AAPL's New York date/exchange partitions the daily counter; no exchange-calendar
or larger-timeframe implementation was added. Prompt 07A is still pending, as
are chart integration of these new raw-derived candles and recorded-session replay.
The Vue dashboard and existing polling/history routes remain unchanged.


## Official Prompt 07A — higher-timeframe verification

Scope: derive request-time history for 1m, 5m, 15m, 1h and 1d from the same resolved
one-minute data. No Prompt 08 chart selector/live aggregated delivery or Prompt 09
playback was implemented. The existing dashboard, WebSocket and polling history
remain in place. No paid API was called and no new Yahoo data was fetched.

### Calendar dependency and compatibility

The free `pandas_market_calendars` library was installed in the existing
Python 3.9.6 `backend/.venv`. Initial version 5.2.4 advertised a compatible Python
requirement but its module import raised a TypeError on a Python-3.10 union
annotation. It was replaced by **4.6.1**, which imported and calculated schedules
successfully. The final runtime requirement is pinned to that version:

```sh
backend/.venv/bin/python -m pip install 'pandas_market_calendars==4.6.1'
```

Resolved `exchange-calendars` is 4.5.6, pandas remains 2.3.3, and NumPy remains
2.0.2. `pip check` reported no broken requirements. The calendar package uses its
shared NYSE US-equity schedule for the NASDAQ alias. Actual 2026 holiday/early-close
outputs were compared with [Nasdaq's official schedule](https://nasdaqtrader.com/Trader.aspx?id=Calendar).
The package is an offline rule source, not a live exchange-halt/announcement feed.
Future calendar changes need maintenance rather than a claim of guaranteed accuracy.

### Instructor example: expected versus observed

The supplied `live_market_workstation/prompts/data/sample-candles.csv` contains
three **CONSTRUCTED INSTRUCTOR TEST DATA** minutes at 14:30, 14:31, and 14:32 UTC on
November 9, 2026. They have volumes 1200, 850, and 1500. Expected five-minute candle:

```json
{
  "timestamp": "2026-11-09T14:30:00Z",
  "open": 100,
  "high": 105,
  "low": 99,
  "close": 104,
  "volume": 3550
}
```

| Check | Expected | Observed |
| --- | --- | --- |
| 5m OHLCV | 100 / 105 / 99 / 104 / 3550 at 14:30 UTC | Exact match |
| 5m coverage | Partial, 3 of 5 minutes | Available 3, expected 5, missing 2 |
| Daily timestamp/OHLCV | Same available data, timestamp at 14:30 session open | Exact match |
| Daily coverage | Partial, 3 of 390 minutes | Available 3, expected 390, missing 387 |
| Add 14:35 minute | Second 5m group, same daily group | 14:30 and 14:35 buckets; daily available count 4 |
| Add next trading session, Nov 10 at 14:30 | Separate daily candle | Two daily candles, one per session |
| Volume unknown vs zero | Null remains unknown; zero remains known | Both distinct; both can have partial coverage |
| Completed interval with gaps | Complete clock interval, partial data | Both statuses retained independently |
| History API raw calculation | Same example derived from saved one-minute results | Exact match for 5m and daily; all five intervals returned successfully |
| Read-only derivation | Raw journal unchanged after requests | Exact before/after equality |

Known volume is the sum of the **available** minute volumes. For the partial 5m
interval, 3550 is not asserted to include trades from the two missing minutes.
Missing minutes are not synthesized as zero. Unknown input minute volume propagates
null. Six candle fields are retained; coverage, completion and volume provenance
are separate metadata.

### Calendar, boundary and as-of checks

| Scenario | Expected and observed result |
| --- | --- |
| March 6 → March 9 DST transition | Open changes 14:30 → 13:30 UTC; close 21:00 → 20:00 UTC |
| October 30 → November 2 DST transition | Open changes 13:30 → 14:30 UTC; close 20:00 → 21:00 UTC |
| Nov 26 Thanksgiving | No regular session; input holiday minutes excluded |
| Nov 27 and Dec 24 early close | Open 14:30 UTC, close 18:00 UTC; daily denominator 210 |
| Final early-close hourly interval | Start 17:30 UTC, end 18:00 UTC, expected 30 minutes |
| Summer hourly anchor | 14:10 UTC minute belongs to 13:30 UTC hourly bucket, not 14:00 |
| Exact 1m/5m/15m/1h boundaries | Next minute at 14:31/14:35/14:45/15:30 starts a new corresponding bucket |
| Regular close timestamp | Close-exclusive: a 16:00 New York bar is not a new regular-session minute |
| All ten 2026 full-day holidays and weekend | Excluded by calendar |
| Intraday gaps | Stay within same daily session; no generated bars |
| Future source timestamp or future availability | Excluded at earlier displayed clock |
| Future base snapshot used for past clock | Rejected; caller must recalculate base snapshot at that clock |
| Late third-minute receipts | Earlier snapshot has two minutes; after arrival gets the complete supplied three-minute example |
| Identified minute high correction | Only appears after its receipt; replaces old price without adding a minute or volume |
| Polling history correction | Earlier as-of uses revision 0, later uses revision 1; latest-state view does not leak future correction |

The raw history test creates labeled test observations whose Prompt 07 one-minute
results match the instructor CSV, so the HTTP check exercises saved raw data →
minute calculation → larger aggregation rather than only aggregating a list in
memory. Polling-dataset and raw-dataset evidence are never combined or presented
as a real live capture. All constructed fixtures remain under tests/evidence.

### Commands, paths, and measured results

```sh
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_timeframes.py \
  docs/evidence/part4-1/prompt07a

backend/.venv/bin/python -m pytest backend/tests -q
# From frontend/:
npm test
npm run build
```

The actual disposable API-test database was `/var/folders/20/7d6ym4q54q907m_10zpjv1zw0000gn/T/prompt07a-test-yuuq5l30/raw.sqlite3`.
Expected/observed candle and metadata payloads for every timeframe are in
`docs/evidence/part4-1/prompt07a/instructor-example.json`, with command output in
`instructor-example.txt`. The artifact also records DST, early-close and boundary
results, zero/unknown volume comparisons and journal preservation.

Final results:

- **166 backend tests passed in 1.50 seconds**, zero failures; 45 new Prompt 07A
  cases plus all 121 existing backend cases. Raw output/JUnit are retained as
  `prompt07a/backend-tests.txt` and `backend-junit.xml`.
- **29 frontend tests passed** after adding the same-origin `/history` proxy;
  output/JUnit in `frontend-tests.txt` and `frontend-junit.xml`.
- **Production build passed** in 336 ms; output in `frontend-build.txt`.
- Final dependency versions are retained in `installed-dependencies.txt`.

The initial calendar import failed as described above; the compatible pinned
version resolved it. No final functional/test failure remains. Existing polling,
raw storage, source-time candle calculation, chart client and original HTTP/WS
contracts continue to pass their checks.

### Current API and remaining scope

`GET /history?symbol=AAPL&timeframe=5m&dataset=raw&as_of=<aware ISO timestamp>`
accepts `1m` (default), `5m`, `15m`, `1h`, `1d`. The default dataset is `raw`;
`dataset=polling` explicitly selects saved Yahoo chart candles. Empty input gives
empty arrays. The old `/observations` route is preserved, not redefined to a new
shape. Invalid symbols/timeframes/datasets or naive clocks return 422; unavailable
SQLite returns 503. Source/dataset provenance is returned. This API performs no
new market-data fetch and no database writes.

Prompt 08 remains: connect these history intervals and forming/revised aggregated
updates to the Vue chart and add a selector. Prompt 09 remains: actual timed,
arrival-order session replay. Request-time `as_of` filtering is safety preparation,
not a claim that either later prompt is complete. Only AAPL's regular equity
session is configured, and static calendar rules are not real-time market-status
or full exchange-trade-coverage verification. No report, commit or push was created.

## Prompt 08 — persistent subscription and visible derived candles

Executed November 10, 2026 during the regular session, approximately 20:47–20:55
UTC. Read official `08-display-live-updates.md`, project instructions, existing
subscription, SQLite recorder, calculators and Vue chart. `design-pipeline.md` did
not previously exist; it now documents the integrated pipeline. No dependency
installation was required. The existing pinned yfinance 0.2.66 environment was used.

### Expected versus observed

| Check | Expected | Observed |
| --- | --- | --- |
| Real upstream | Receive an actual AAPL quote through Yahoo WebSocket | PASS: raw quote 349.44, source 2026-11-10T20:49:02Z, durable arrival 96; `live-wire-trace.json` includes original fields and backend receipt |
| Durable before delivery | SQLite arrival exists before derived message is received | PASS: arrival/payload/source time matched; entire wire candle and metadata snapshot equaled an independent SQLite calculation at its as-of clock |
| Visible chart trace | Visible time/OHLC correspond to committed raw inputs | PASS: captured DOM arrival 229, source milliseconds 1794343862000 (20:51:02Z), backend receipt 20:51:03.511861Z, raw price 349.805. Visible 20:51 candle O=349.78 H=349.81 L=349.77 C=349.81 (display rounding); all five ledger rows matched independent SQLite aggregation |
| Forming and next interval | Update last bar and append next interval | PASS: genuine screenshots/ledger include forming 20:51 bar and elapsed 20:50 bar; recovered chart includes new 20:52 bar. Unit tests check in-place updates, old corrections and aggregation boundaries |
| Volume honesty | Unknown without valid cumulative baseline | PASS: genuine raw minute volumes were null and displayed Unknown, histogram whitespace; no synthetic zero or invented trade volume |
| Upstream disconnect | Browser can remain connected while upstream fails | PASS after fallback fix below: header Connected; upstream unavailable/socket closed; “Upstream unavailable · polling fallback”, HTTP poll → WebSocket, delayed/polled label |
| Upstream recovery | Retry subscription, persist new quotes, return to raw | PASS: after clearing test interruption, UI available/socket open, Yahoo WS → FastAPI WS, genuine newest source 20:52:40Z, backend receipt 20:52:41Z, current raw candle close 349.70 |
| Timeframes | Load matching history and live subscription for all five frames | PASS: browser selection requests all five frame-specific HTTP/WS URLs (server log); five-frame automated HTTP/WS comparisons pass; raw daily screenshot shows Daily/forming/unknown volume and partial session coverage |
| Duplicates and corrections | Retain arrival trace, no double-counting, revise candles | PASS with explicitly constructed tests; genuine provider correction was not observed or claimed |
| Safe shutdown | Stop shared receiver and close its connection | PASS in automated reconnect/shutdown test and normal evidence-server shutdown |

### Failure discovered and corrected

The first controlled upstream outage made browser delivery fail: history returned
422 (“Base candles must start on a UTC minute boundary”). The real Yahoo chart
response included an instantaneous final quote timestamp rather than a minute bar.
The aggregation adapter now excludes non-minute rows while retaining them in the
legacy SQLite history. A regression test checks both exclusion and preservation.
The outage was repeated successfully after restarting the backend with this fix.
The server log deliberately retains the initial failure and marked test-only
connection errors; they are not unreported successful checks.

The interruption used `backend/tests/evidence/prompt08_server.py`, a test-only
connection subclass controlled by `/tmp/trading-dashboard-prompt08-control.json`.
It throws an explicitly labeled connection error but supplies **no fake prices**.
Polling prices and recovered WebSocket quotes were genuine Yahoo responses. No
production test-control endpoint was added. The disposable database was
`/tmp/prompt08-live-20261110.sqlite3`; the application's default database was not used.

### Evidence and reproducibility

Evidence directory: `docs/evidence/part4-1/prompt08/`.

- `live-wire-trace.json` / `.txt`: original decoded payload, persisted row, complete
  derived wire state, UTC clocks and assertions.
- `visible-live-dom.json`, `visible-sqlite-comparison.json`, `live-1m.jpg`: visible
  chart/ledger and independent as-of SQLite comparison. Screenshot capture follows
  DOM capture during an active feed, so the newest source timestamp can advance.
- `upstream-outage.jpg` / `-dom.txt`: corrected fallback while browser stays connected.
- `upstream-recovered.jpg` / `-dom.txt`: genuine raw recovery.
- `daily-raw.jpg` / `-dom.txt`: raw daily aggregation; `daily-polling.*` separately
  records polling daily history. `daily-loading.jpg` records the transient loading
  state and is not used as proof of completed history loading.
- `timeframe-switches.json` records browser state snapshots. Its convenience string
  check for “1 day” is false because the actual UI label is “Daily”; subsequent
  daily DOM/screenshot and all-frame endpoint tests verify the actual result.
- Backend/frontend server logs, automated-test text/JUnit, production-build output.

Reproduce wire trace while the local evidence servers are running:

```sh
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_live_chart.py \
  /tmp/prompt08-live-20261110.sqlite3 docs/evidence/part4-1/prompt08/live-wire-trace.json
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_prompt08_dom.py \
  /tmp/prompt08-live-20261110.sqlite3 docs/evidence/part4-1/prompt08
```

The first command is bounded and fails explicitly if no genuine matching quote is
received. The second compares the previously captured visible DOM at its own
snapshot clock. Display prices use decimal rounding to two places; comparisons
account for this instead of Python's different default tie rounding.

### Final automated validation and remaining limits

- Backend: **178 passed**, including all prior raw storage, revision, source-time
  candle, calendar/timeframe and polling tests plus persistent-receiver integration.
- Frontend: **34 passed**, covering client reconnect, timeframe callback isolation,
  stale HTTP response rejection, source replacement, raw age, status separation,
  forming state, older revisions and unknown-volume chart behavior.
- Production build: **passed**. Exact output and durations are in the evidence files.

The real visual check passed; it is not pending. This verifies receipt and display,
not exchange latency, complete trade coverage, or correct attribution of a genuine
minute's volume. Yahoo sends quotes over a true upstream WebSocket; the preserved
fallback remains HTTP polling every 30 seconds. The app never guarantees either
source is real-time. The adapter depends on two private pinned-yfinance members;
future upgrades require re-verification. Reconnects cannot recover unreceived raw
observations. Complete intervals can remain partially covered and revisable.

Prompt 09 timed arrival-order replay remains unimplemented. Automated corrections
and failure fixtures are labeled as constructed; no real provider revision was
claimed. No report.md, commit, push or paid API call was made.

## Prompt 09 — read-only recorded-observation replay

Executed November 10, 2026, approximately 22:32–22:39 UTC, after the regular market
session. Read official `09-replay-recorded-observations.md`, AGENTS.md and the
existing pipeline, raw journal, source-time calculator and Vue chart. No dependency
installation or paid service was needed. Prompt 09 changes add replay only; live
Yahoo WebSocket delivery and the HTTP polling fallback remain available.

### Offline genuine-session verification

Copied the genuine Prompt 08 SQLite session with SQLite's backup API to disposable
`/tmp/prompt09-replay.sqlite3`. Started the normal production backend with
`DATABASE_PATH` pointing to that copy and **both** `YAHOO_STREAM_ENABLED=false`
and `YAHOO_FEED_ENABLED=false`. The Vue dashboard used the same-origin proxy.
No replay test-control routes, fake prices or external Yahoo requests were used.
The owner’s default database was not modified.

Selected AAPL backend receipt range **2026-11-10T20:50:00Z through
20:50:59.999999Z**, inclusive. It contains **69 arrivals**, ending at durable
arrival **224**. The first received source observation belongs to 20:49:59, so the
visible selection correctly also touches the preceding 20:49 candle. Earlier
journal context supplies prior OHLC values within touched candles and volume
baselines; the receipt range does not invent truncated source-time bars.

| Check | Expected | Observed |
| --- | --- | --- |
| Offline playback | Operate without Yahoo upstream | PASS: both workers disabled; UI shows Replay / AAPL, Replay · recorded data, SQLite arrival replay, upstream not required/socket closed |
| Source versus arrival order | Late source data appears at its receipt sequence | PASS: API advances durable sequence; same-receipt fixtures do not leak later arrivals; source times are unchanged |
| Genuine minute OHLC | Independently derive from saved SQL records | PASS: 20:50 minute O=349.70, H=349.90, L=349.62, C=349.80; identical visible chart and ledger |
| Genuine minute volume | Preserve uncertainty in saved data | PASS: volume null / Unknown. SQL shows multiple independent records with the same source timestamp but different cumulative counters; e.g. 20:50:00 has 19,859,039 then 19,869,321. No correction identity justifies collapsing these messages, so volume attribution is ambiguous |
| Replay clock | Clock follows saved receipt, not current wall time | PASS: final clock 2026-11-10T20:50:59.503964Z, source 20:50:59Z; playback ends with the minute still forming |
| Two API runs | Identical complete state at every step | PASS: all 69 frame objects equal, including candle metadata and clocks; per-frame hashes saved |
| Two visible runs | Identical final rows, cursor and clock | PASS: both completed in browser at 69/69; independent DOM comparison matched the SQL-verified API state |
| Counts / records | No stored observation changes | PASS: raw rows 454 → 454; arrival journal 454 → 454; polling candle versions 1,958 → 1,958; full-record SHA-256 unchanged |
| Timeframe switching | Recalculate same cursor, no future advance | PASS: browser 5m screenshot retains arrival 224 and replay clock; automated API/UI tests check no-advance calculation |
| Empty selection | Clear message, no stale candles | PASS: next-day empty range shows 0/0 and “No recorded observations in this selection.”; chart cleared |
| Return to live dashboard | Existing cached chart and status remain usable | PASS: normal dashboard restored saved polling bars and closed-market/paused status |

The full-record hash before and after two API runs was
`70dc9aa79bb0d16a30cf58c97cba2bc76a6bbfd66d8f86fabe2b1ba14d239218`.
The browser repeats and empty-selection checks also ran against the same feed-off
copy. The evidence verification command was repeated after browser checks to
confirm the saved record hash/counts still matched.

### Constructed edge-case tests (not genuine provider corrections)

`backend/tests/test_replay.py` uses a separate disposable SQLite database. Its
pre-range cumulative baseline is 1,000; received prices/counters are 100/1,004,
101/1,011, then late 103/1,009. At the late arrival step the expected and observed
minute is **O=100 H=103 L=100 C=101 V=11**. An explicit correction changes the middle
price to 104 only at the correction's arrival; the earlier frame remains unchanged.
An exact duplicate advances the arrival trace without increasing volume. A next-
minute arrival changes completion. Repeating all frames gives identical objects
and unchanged saved records. Additional checks cover frozen high-water exclusion
of newly appended records, same-time receipts, backward receipt-clock adjustment,
empty ranges, invalid cursors, unsupported intervals/symbols and naive clocks.

The real session contained no identifiable provider correction; correction behavior
is verified by those labeled fixtures rather than claimed as observed live behavior.

### Automated tests and saved evidence

- **Backend: 182 passed** (all 178 prior tests plus four replay tests).
- **Frontend: 40 passed** (all 34 prior tests plus replay controls and mode-isolation
  tests): load/restart, stepping/frozen cursor, automatic playback, timeframe
  recalculation, empty result, stale-range response rejection, validation errors,
  and incoming live updates isolated from the replay chart.
- **Production build: passed**, 347 ms in the final recorded run.

Outputs are under `docs/evidence/part4-1/prompt09/`: backend/frontend text and JUnit,
build output, backend-offline/frontend logs, `real-replay-comparison.json` with
SQL-derived expectations and saved counter examples, two replay screenshots/DOM
captures, `visible-replay-comparison.json`, 5m screenshot/DOM and empty-range proof.

The first browser attempt exposed the missing `/replay` Vite proxy (HTML returned
instead of API JSON). Adding the same-origin proxy resolved it; all subsequent
browser/API checks passed. An initial test compared equivalent ISO strings with
and without fractional seconds; it now compares parsed UTC instants. The first
independent volume check looked for a counter regression; inspecting actual SQL
records established same-timestamp counter ambiguity instead, and the final
verification explicitly checks that observed condition. No unobserved volume
behavior is claimed.

Reproduce the evidence with the offline backend and Vue running:

```sh
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_replay.py \
  /tmp/prompt09-replay.sqlite3 docs/evidence/part4-1/prompt09/real-replay-comparison.json
backend/.venv/bin/python backend/tests/evidence/verify_replay_dom.py \
  docs/evidence/part4-1/prompt09
```

### Remaining limitations

No final test failure or required Prompt 09 check remains pending. Playback uses
fixed 300 ms steps plus request time, preserving receipt order rather than original
gaps. Only saved raw AAPL sessions are offered; polling-only history cannot recreate
raw arrivals. Prefix recalculation per step is suitable for this assignment's small
recordings, not an optimized long-session replay engine. Unknown volume and partial
coverage remain honest limitations of the captured source. Replay requires the local
backend, even though Yahoo can be disconnected. No report.md, commit, push or paid
API call was made. Submission/report writing remains with the project owner.

## Prompt 09A — Simple moving averages

Verified November 16, 2026 on local branch `part4-2`. The branch starts from
Part 4.1 main commit `a806b32b6608ef3b2f9c4230ba3660409c7e0ebb`.
The instructor's constructed closes were loaded into an isolated SQLite test
database with both Yahoo workers disabled. The prices in this check are synthetic.
Each receipt followed the end of its source candle so the seven replay steps
each revealed one additional completed minute.

| Candle (UTC) | Close | Short SMA (2) | Long SMA (3) | Confirmed crossover |
| --- | ---: | ---: | ---: | --- |
| 14:30 | 13 | Unavailable | Unavailable | None |
| 14:31 | 10 | 11.5 | Unavailable | None |
| 14:32 | 7 | 8.5 | 10 | None |
| 14:33 | 13 | 10 | 10 | None |
| 14:34 | 19 | 16 | 13 | Up |
| 14:35 | 7 | 13 | 13 | None |
| 14:36 | 1 | 4 | 9 | Down |

A single history calculation and all seven successive replay snapshots matched
the hand calculation. Each replay snapshot matched the corresponding batch
prefix, including both warm-up gaps and ties. In the browser, Replay displayed
the upward marker at 14:34 UTC and the downward marker at 14:36 UTC, with both
SMA lines. The fifth replay step displayed 16.00 and 13.00. The final step
displayed 4.00 and 9.00. Changing the long period to 4 at the fifth step kept
the cursor at 5 of 7 and changed the long value to 12.25. Trying equal periods
showed an error and kept the applied settings.

Backend tests verify that a forming candle cannot fill a window or emit a
signal, a missing minute consumes no window slot, and a recorded correction
changes the affected averages and signals only after its arrival becomes
available in replay. Additional tests cover precision before rounding and period
validation in HTTP and WebSocket requests. Frontend tests verify period controls,
line and marker data, rejection of stale overlays, and replay cursor preservation.

- **Backend** · 193 tests passed.
- **Frontend** · 44 tests passed.
- **Production build** · passed. Vitest and Vite ran through the existing Node
  runtime because the local npm launcher had a missing module.

[Batch and replay results](evidence/part4-2/prompt09a/instructor-example.json) ·
[Browser screenshot with both markers](evidence/part4-2/prompt09a/instructor-replay-markers.jpg) ·
[Test and build logs](evidence/part4-2/prompt09a/)

To reproduce the numerical comparison, run from the repository root with a
new disposable SQLite path:

```sh
fixture_dir=$(mktemp -d)
PYTHONPATH=. backend/.venv/bin/python backend/tests/evidence/verify_sma.py \
  "$fixture_dir/instructor.sqlite3" --output "$fixture_dir/instructor-example.json"
```

For the browser check, run the backend against that fixture with both Yahoo
workers disabled. In the dashboard, set periods to 2 and 3, select Replay, and
load and play the seven recorded arrivals. The screenshot and browser captures
in the evidence folder use this constructed fixture.

## Prompt 09C · Paper trading

Verified November 17, 2026 on `part4-2` using a disposable SQLite database.
The browser used the real Vue controls and FastAPI order endpoints. Both Yahoo
workers were disabled. A loopback test-only receiver delivered the three
constructed prices through the usual raw quote handler after the associated
orders were submitted. The production entry point excludes that test receiver.

| Browser action and next quote | Expected cash and shares | Observed cash and shares |
| --- | --- | --- |
| Buy 4, before any eligible quote | $1,000 and 0, pending | $1,000 and 0, pending |
| Buy 4 at $100 | $600 and 4 | $600 and 4 |
| Sell 1 at $110 | $710 and 3 | $710 and 3 |
| Close 3 at $105 | $1,025 and 0 | $1,025 and 0 |
| Sell 1 from the empty position | Rejected, $1,025 and 0 | Insufficient shares, $1,025 and 0 |
| Restart the backend and reload Vue | $1,025 and 0, exactly three fills | $1,025 and 0, exactly three fills |

The test server accepted the first Buy request and returned a synthetic 503
to represent a lost response. **Retry order request** sent the same request ID.
The dashboard showed one pending Buy before the first price was delivered.
After all three fills and the rejected sale, the test backend was stopped and
the normal FastAPI app was started against the same database with both feeds
disabled. A read-only SQLite query confirmed exactly three fills and four order
rows. The filled quantities, prices, and final balances matched the browser.
Each fill linked to its triggering arrival and followed its order submission.

Automated tests also covered invalid quantities, cash and position checks for
competing pending orders, duplicate and revised quotes, late and future-dated
source timestamps, pending orders surviving shutdown, full rollback on write
failure, and paper replay advancing only as saved quotes are revealed. The
frontend tests exercised balances and fills, rejection, an idempotent retry,
account switching, and paper replay opt-in.

- **Backend** · 207 tests passed.
- **Frontend** · 49 tests passed.
- **Production build** · passed using the installed Vite entry point. The local
  npm launcher was missing a module, so Vitest and Vite ran directly through Node.

[Browser results](evidence/part4-2/prompt09c/browser-results.json) ·
[SQLite comparison after restart](evidence/part4-2/prompt09c/sqlite-after-restart.json) ·
[Dashboard after restart](evidence/part4-2/prompt09c/simulated-account-after-restart.jpg) ·
[Test and build logs](evidence/part4-2/prompt09c/)

## Prompt 09D · Paper profit and loss

Verified November 17, 2026 on `part4-2`. The browser used Vue and the normal
paper order endpoints with a new $1,000 simulated account. The offline
`backend/tests/evidence/pnl_server.py` fixture delivered the instructor's
constructed quotes and completed the two one-minute candles. Both Yahoo
workers were disabled. The production app has no fixture routes.

| Event | Cash | Shares | Realized | Unrealized | Total |
| --- | ---: | ---: | ---: | ---: | ---: |
| Buy 4 at $100 | $600 | 4 | $0 | $0 | $0 |
| Completed candle at $110 | $600 | 4 | $0 | $40 | $40 |
| Sell 1 at $110 | $710 | 3 | $10 | $30 | $40 |
| Completed candle at $95 | $710 | 3 | $10 | −$15 | −$5 |
| Close 3 at $105 | $1,025 | 0 | $25 | $0 | $25 |

The expected amounts above matched the Vue summary at every step. A direct
SQLite query matched all five displayed history rows, including each source,
price, timestamp, and balance. After stopping the fixture backend and starting
the standard backend against the same database, the browser and SQLite
matched again. Exactly three fills and five P&L rows persisted. No discrepancy
was observed.

Backend tests cover fractional weighted cost, keeping the remaining cost after
partial sales, old fill reconstruction, repeat processing, a stale valuation
with intact history, and replay prefix isolation. Frontend tests cover loss
display, source and price timestamps, and unavailable current amounts with
earlier rows still visible.

- **Backend** · 211 passed.
- **Frontend** · 51 passed.
- **Production build** · passed. Vitest and Vite ran through the existing Node
  runtime because the npm launcher was missing a module.

[Before restart browser results](evidence/part4-2/prompt09d/browser-before-restart.json) ·
[Before restart SQLite query](evidence/part4-2/prompt09d/sqlite-before-restart.json) ·
[After restart browser results](evidence/part4-2/prompt09d/browser-after-restart.json) ·
[After restart SQLite comparison](evidence/part4-2/prompt09d/sqlite-after-restart.json) ·
[After restart screenshot](evidence/part4-2/prompt09d/pnl-after-restart.jpg) ·
[Test and build logs](evidence/part4-2/prompt09d/)

## SMA crossover backtest verification

Verified November 17, 2026 on local branch `part4-2`. A disposable SQLite
fixture provides nine **constructed** AAPL quote arrivals on November 9,
2026. The browser uses the normal FastAPI entry point with both Yahoo workers
disabled and the real Vue controls. The test selects 2/3 SMA periods and
$1,000 initial cash. The seven completed closes are 13, 10, 7, 13, 19, 7, and 1.
The final quote arrives in an unfinished eighth minute.

| Decision time (UTC) | Short / long SMA | Trade at later receipt | Cash after fill | Shares |
| --- | --- | --- | ---: | ---: |
| 15:05:00 | 16 / 13, up | Buy 1 at $17 at 15:05:04, arrival 6 | $983 | 1 |
| 15:07:00 | 4 / 9, down | Close 1 at $5 at 15:07:04, arrival 9 | $988 | 0 |

Final realized P&L is −$12, unrealized P&L is $0, and equity is $988. In the
equity history, cash of $983 plus the next completed close of $7 gave $990
before the close of $1 marked equity at $984. The $5 exit then moved cash and
equity to $988. These hand calculations matched the API and browser results.

The backend test compares crossover values and directions with the batch SMA
calculator for every increasing receipt prefix. It checks that an unfinished
signal candle produces no order, missing minutes add no price, and a correction
before the decision may change it. The same correction received after the
deadline leaves the recorded signal unchanged. Tests also cover delayed
old-source observations, same-boundary receipts, duplicate quotes, a pending
last order, insufficient cash, invalid settings, empty ranges, and repeat runs
that leave the paper account, P&L ledger, and receipt journal identical.

The browser test checked required dates, both signal directions, later fill
times, the curve, identical results after a rerun, an empty date range, and
unchanged cash, share count, and order history upon returning to the live
dashboard.

- **Backend** · 223 tests passed.
- **Frontend** · 60 tests passed.
- **Production build** · passed using the installed Vite and Vitest entry
  points under Node. The local npm launcher was incomplete.
- **Browser workflow** · passed against the disposable fixture.

[API result](evidence/part4-2/backtest/instructor-api.json) ·
[Browser assertions](evidence/part4-2/backtest/browser-results.json) ·
[Browser screenshot](evidence/part4-2/backtest/instructor-backtest.jpg) ·
[Test and build logs](evidence/part4-2/backtest/)

For a repeatable browser check, seed a fresh database with
`backend/tests/evidence/backtest_server.py`, start the normal backend with both
Yahoo workers disabled, then start Vue. The CUA browser test is
`backend/tests/evidence/verify_backtest_browser.mjs`.

## Final Part 4.2 offline verification

Local verification used Chrome, Node 22, and the existing backend environment.
The backend suite passed **223 tests**, the frontend suite passed **60 tests**,
and the Vite production build passed. The local npm launcher was incomplete,
so the frontend tests and build used the installed Vitest and Vite entry
points directly. The workflow YAML, push and pull request triggers, offline
settings, shell syntax, failure propagation, and artifact upload configuration
passed local checks.

The smoke command ran against two fresh SQLite fixtures with both Yahoo
workers disabled. Each Chrome run checked the following:

| Check | Expected and observed |
| --- | --- |
| SMA | The chart showed 3.00 and 4.33 for periods 2/3, then 4.33 and 8.00 for periods 3/4. |
| Paper orders | Buy 4, sell 1, and close 3 each waited for the next eligible fixture quote. The three fills used $100, $110, and $105. |
| Paper P&L | The $95 completed-candle mark produced −$5 total P&L. The final account held $1,025 cash and zero shares, with $25 realized and $0 unrealized P&L. |
| Backtest | Both submissions showed upward and downward crossovers, later fills at $17 and $5, and $988 final equity with −$12 total P&L. The paper account still had its original $1,000 and no orders when the browser returned from Backtest. |
| SQLite | Each disposable database retained all nine original fixture observations and contained five new fixture observations, three fills, and five P&L entries. The two runs returned identical browser assertions and SQLite results. |

The initial browser attempt failed because Chrome's hostname block also
matched the loopback address. After exempting loopback, the order-count check
exposed a difference between displayed capitalization and the source status
text. Both issues were corrected before the successful runs. A deliberate
Chrome launch failure returned status 1, stopped both local servers, and
removed the temporary fixture directory. File-content checks confirmed the
local saved observations and paper account database stayed unchanged.

[Backend log](evidence/part4-2/final-automation/backend-tests.txt) ·
[Frontend log](evidence/part4-2/final-automation/frontend-tests.txt) ·
[Build log](evidence/part4-2/final-automation/frontend-build.txt) ·
[Unit and build isolation check](evidence/part4-2/final-automation/unit-isolation.txt) ·
[Workflow checks](evidence/part4-2/final-automation/workflow-checks.txt) ·
[Cleanup log](evidence/part4-2/final-automation/cleanup-check.txt)

[First smoke run](evidence/part4-2/final-automation/smoke-run-1/) ·
[Second smoke run](evidence/part4-2/final-automation/smoke-run-2/) ·
[SMA screenshot](evidence/part4-2/final-automation/smoke-run-1/smoke-sma.png) ·
[Paper and P&L screenshot](evidence/part4-2/final-automation/smoke-run-1/smoke-paper-pnl.png) ·
[Backtest screenshot](evidence/part4-2/final-automation/smoke-run-1/smoke-backtest.png)

These screenshots show constructed test observations. Hosted GitHub Actions
completed successfully for commit `10f6e7c40b5b380be202b034cb8309126a9cce6d`.
The run passed 223 backend tests, 60 frontend tests, the production build, browser
smoke testing, and evidence upload. Backend tests reported nine dependency
deprecation warnings. [Successful workflow run](https://github.com/Meshal9993/trading-dashboard/actions/runs/44643421817)

### Part 4.2 submission recording

The supplied November 20 recording is saved as
`docs/evidence/part4-2/final-demo.mov`. Its bytes match the original source.
The exact duration is 62.76 seconds, which exceeds the earlier 60-second target
by 2.76 seconds. Native playback decoding completed for all 2,143 video frames
without an error. The file has no audio track.

The recording shows SMA lines and crossover markers, paper controls and existing
P&L/fill history, and backtest results of $988 equity and −$12 total P&L. The
filmed Buy stays pending, while Sell and Close attempts are rejected for
insufficient shares. Part of the equity curve is visible near the end. The
backtest trade rows are outside the recorded view.
[Final Part 4.2 video](evidence/part4-2/final-demo.mov)

### Chrome startup verification

Both attempts of [run 44682729956](https://github.com/Meshal9993/trading-dashboard/actions/runs/44682729956)
passed 223 backend tests, 60 frontend tests, and the production build, then failed
before dashboard navigation. Chrome was still running when the shared 12-second
wait expired without a `DevToolsActivePort` file. The logs contained D-Bus
warnings, which do not establish the cause of the startup delay.

The launcher now uses a separate 45-second Chrome startup deadline and records
its version, readiness timing, and full stderr. The application assertion body
is byte-for-byte identical to the previous version, including its 12-second
waits. A controlled 15-second Chrome delay reproduced the previous startup
failure. With the fix, Chrome became ready in 15,968 ms and the full SMA, paper
trading, P&L, backtest, and SQLite checks passed. A forced launch failure still
returned status 1. Saved database fingerprints matched before and after these
runs. Local checks also passed all 223 backend tests, 60 frontend tests, and the
production build.
[Local startup verification evidence](evidence/part4-2/chrome-startup-fix/)

## Part 4.3 Stage 1 · Frozen decision API

Verified locally on December 3, 2026, on `part4-3`. These are constructed offline
observations and controlled provider responses, not real Yahoo captures or live
AI results. Both Yahoo workers are disabled in backend tests; the default model
boundary is a deterministic mock. No live provider request, paid call, dependency
installation or saved-account reset was performed. Existing paper-trading tests
still create orders in disposable databases; Stage 1 analysis creates none.

Command from the repository root:

```sh
backend/.venv/bin/python -m pytest backend/tests -q
```

Observed result: **303 passed in 9.93 seconds, zero failures**, including 80 new
Stage 1 checks: 52 API/integration cases, 17 provider cases and 11 storage/schema
cases. The existing 223 backend tests remain included in that total.

| Check | Expected | Observed |
| --- | --- | --- |
| Frozen upward-crossover example | Completed closes 13, 10, 7, 13, 19; short/long periods 2/3 give 16/13 and an upward crossover | PASS: mock proposes BUY 1; saved account remains $1,000 cash, zero shares, zero orders |
| HOLD and SELL | HOLD proposes zero shares; downward signal with a constructed four-share account permits SELL 1 | PASS: proposals saved, no cash/share/fill/P&L changes |
| Strict output validation | Reject unsupported actions, extra fields, malformed output, fractional/string/boolean/unsafe quantities and insufficient cash/position | PASS: schema failures saved as `invalid_output`; unsupported strategy/account proposals saved as `invalid_decision` |
| Missing/incomplete context | No completed data, insufficient SMA warmup and partially covered higher intervals must not reach the provider | PASS: distinct `missing_market_data` or `incomplete_snapshot` audit statuses; malformed API requests return 422 before analysis |
| Freshness | Reject old candles, expired snapshots, changes while awaiting a provider and account/replay-cursor changes | PASS: HTTP 409; live candle age checked independently of the 180-second snapshot lifetime |
| Provider failures | Unavailable/failed provider and bounded timeout produce separate failures without execution | PASS: HTTP 503 / 504 with saved status; private exception text is omitted |
| Real-provider configuration | Selecting OpenAI, even with a placeholder key, must not send a request | PASS: disabled adapter returns 503; network-send spy records zero calls |
| Revision and persistence | Existing snapshot stays unchanged; a new capture can contain the later correction; records survive restart | PASS: original close remains 19, newly captured corrected close is 1, original snapshot/decision restored by GET after restart |
| Replay and future data | Exclude arrivals/revisions beyond the account cursor and future source/receipt timestamps | PASS: replay retains the pre-correction value and saved prefix boundary |
| Immutability | Reject UPDATE, DELETE and INSERT OR REPLACE of saved evidence | PASS: both snapshot and audit tables enforce guards, including with recursive delete triggers disabled |
| Read-only trading boundary | Before/after rows in account, order, fill, P&L and market tables remain identical | PASS: only snapshot/audit inserts; every decision response has `read_only=true`, `execution_eligible=false` |

The manual API freezes facts available at capture (`as_of`) and the current
simulated-account state. The candle's earlier `interval_end` is retained
separately; this endpoint does not claim to reconstruct the exact account at a
past candle close. Future automation must supply its own completed-candle
decision boundary and transactional execution checks. All Stage 1 results are
proposals only, including a `valid` decision.

Saved file fingerprints before/after the full suite matched for the local SQLite
database and report.md. Protected `main` and `part4-2` branch heads were unchanged.
Frontend files were not changed, so frontend/build/browser checks were not rerun
for this backend-only milestone. Vision, agent review, automation, chatbot and
voice remain unimplemented. Live model/image/voice verification remains pending
under the no-paid-call restriction; mock checks do not satisfy those live checks.

[Full backend log](evidence/part4-3/stage1/backend-tests.txt) ·
[Preservation checks](evidence/part4-3/stage1/preservation-check.json) ·
[Stage 1 evidence index](evidence/part4-3/stage1/README.md)

## Part 4.3 Stage 2 · Frozen chart analysis and grounded chat

Verified locally on December 3, 2026, on `part4-3`. All market observations,
model replies and provider failures used here are constructed offline fixtures.
No live text/vision call was made. Real-provider adapters remain hard-disabled.
The unit/API tests use disposable SQLite databases; browser fixtures and control
routes exist exclusively under `backend/tests/evidence/`.

### Final commands and measured results

| Check | Command | Observed |
| --- | --- | --- |
| Backend | `backend/.venv/bin/python -m pytest backend/tests -q` | **355 passed in 7.28s**, including the 303 Stage 1/existing tests and 52 new Stage 2 cases |
| Frontend | `node node_modules/vitest/vitest.mjs run` from `frontend/` | **102 passed in 829ms**, including 42 new Stage 2 cases |
| Production build | `node node_modules/vite/bin/vite.js build` from `frontend/` | **PASS in 794ms**, 33 modules; JS bundle 323.82 kB / 109.84 kB gzip |
| Stage 2 browser | `backend/.venv/bin/python scripts/smoke.py --scenario stage2` | **PASS**, actual Vue/Lightweight Charts/FastAPI/SQLite with mock providers |
| Existing trading browser | `backend/.venv/bin/python scripts/smoke.py` | **PASS**, existing SMA, paper trading, P&L and deterministic backtest assertions |

The local shell has no npm executable. The existing app-bundled Node v24.22.3
could not load Rollup's native module because of macOS signing restrictions.
Verification used an ad-hoc signed temporary copy of that installed runtime,
`/tmp/ist402-stage2-node.qgMM1Y/node`, with the existing Vite/Vitest entry points.
Browser commands set `SMOKE_NODE` to this copy. The original app runtime and
project dependencies were unchanged; no runtime, package or browser was
downloaded or installed. CI's configured Node 22 was not exercised locally.

### Expected versus observed

| Check | Expected | Observed |
| --- | --- | --- |
| Frozen chart and Python values | Five completed candles with closes 13, 10, 7, 13, 19; periods 2/3 give SMA 16/13, upward crossover | PASS: snapshot facts, actual chart and saved BUY proposal match |
| Future-data exclusion | A later fixture candle with close 999 must appear only on the live chart | PASS: live view advanced to six candles; saved snapshot/capture retained five and close 19 |
| Actual PNG transport | Capture real chart pixels, labels, volume, SMA lines and marker; match snapshot metadata and retained image bytes | PASS: browser decoded 1296×556 PNG with both candle colors; saved PNG SHA-256 `9c126fea018ec4fbe95450bc01a484646c14fc94dec75f27f687badfbc3b70e8`; browser PNG equals SQLite BLOB byte for byte |
| Vision interpretation | Controlled named action/crossover/evidence must be distinct from Python facts | PASS: mock returns BUY/up/sufficient; malformed, conflicting, unreadable and unsafe interpretations are rejected in API tests |
| Grounded chat | Cite the selected saved SMA, paper orders, P&L and decision; decline unsupported questions and execution requests | PASS: browser shows SMA 16/13/up, zero orders, flat $0 P&L, saved BUY proposal and refusal to place trades |
| Nonzero account grounding | A disposable simulated buy of four at $20 gives $920 cash; a completed $25 valuation gives $20 unrealized P&L | PASS: chat's Python answer uses those saved values even when injected interpretation falsely claims $999999; no additional order or accounting changes |
| Failure handling | Reject invalid/oversized PNGs, mismatches, missing context, malformed/ungrounded replies and unavailable/timed-out providers | PASS: explicit 404/413/422/503/504 states; simulated browser vision outage displays `provider_unavailable` |
| Historical context and persistence | Later revisions must not change selected evidence; expired snapshots remain readable without relaxing Stage 1 decision checks | PASS: old facts/image/chat survive restart; Stage 1 still rejects expired decision requests |
| Read-only boundary | Stage 2 creates no orders, fills or P&L entries | PASS: browser SQLite contains zero orders/fills/P&L entries, $1,000 cash and zero shares; API tests compare all market/account rows |
| Responsive UI | Mobile controls remain readable with no page overflow | PASS: 390px browser viewport, stacked controls wider than 250px and no horizontal overflow; screenshot inspected |
| Existing trading behavior | Preserve three next-observation fills and backtest outcomes | PASS: regression browser/SQLite confirms $1,025 cash, zero shares, $25 realized/$0 unrealized, and repeatable $988 backtest equity |
| Isolation and cleanup | Keep saved DB/sidecars, report and protected branches unchanged; stop test servers | PASS: fingerprints and branch heads match; teardown closes the local test ports |

### Earlier attempts and limits

The initial browser launch was blocked by sandbox loopback-port restrictions
before any server started. An authorized run with local-server access resolved
that environment issue. The new browser harness initially accessed SMA inputs
before Vue was ready; a visible-button readiness wait corrected it. Its pixel
assertion then correctly found no red bodies in the original one-price-per-minute
fixture. The fixture was expanded to opening/closing observations with both candle
directions, preserving the exact close/SMA example and keeping the assertion.
Screenshot review also exposed cramped mobile controls; the layout was stacked
and a width assertion added. All final checks pass. Earlier failure logs remain
under the evidence index, separately from the final successful run.

The vision mock **does not recognize images**; it receives the actual PNG and
mirrors Python-calculated facts. PNG metadata checks establish declared snapshot
matching, not cryptographic proof against arbitrary forged uploads. Text chat
uses deterministic evidence topics/templates rather than an unrestricted live
language model. Free provider interpretations are explicitly unverified; factual
answers come from Python and saved evidence. Chat is scoped to one selected
snapshot, not the entire current database or a new market quote. Image/chat may
read expired historical snapshots; they never authorize execution.

Final parser checks additionally reject non-finite/deeply nested PNG metadata
and invalid chunk types with audited 422 responses. The retained actual browser
PNG was revalidated successfully against that final parser; see
[the measured result](evidence/part4-3/stage2/final-png-validation.json).

Agent review, automated trading and voice remain later stages. No live-provider
accuracy or hosted CI result is claimed. Nothing was committed or pushed. The
existing workflow includes the new unit tests/build through its normal commands;
the additional Stage 2 browser scenario is currently a separate local command.

[Stage 2 evidence index](evidence/part4-3/stage2/README.md) ·
[Backend log](evidence/part4-3/stage2/backend-tests.txt) ·
[Frontend log](evidence/part4-3/stage2/frontend-tests.txt) ·
[Build log](evidence/part4-3/stage2/production-build.txt) ·
[Final browser/SQLite evidence](evidence/part4-3/stage2/browser/run-tia60n_b/) ·
[Trading regression](evidence/part4-3/stage2/trading-regression/run-d2_hff9h/) ·
[Preservation checks](evidence/part4-3/stage2/preservation-check.json)

## Part 4.3 Stage 3 · Independent agent review

Verified locally on December 3, 2026, on `part4-3`. All analyst/reviewer replies,
market observations, vetoes and outages used here are deterministic offline
fixtures. No live model, paid API or brokerage connection was used.

### Final results

| Check | Observed result |
| --- | --- |
| `backend/.venv/bin/python -m pytest backend/tests -q` | **437 passed in 11.08s**, including the previous 355 and 82 Stage 3 cases (50 review/API/storage, 32 independent-provider cases) |
| Frontend Vitest entry point | **134 passed in 1.38s**, including the previous 102 and 32 Stage 3 cases |
| Frontend Vite production build | **PASS in 1.45s**, 35 modules; JavaScript 333.08 kB / 112.26 kB gzip |
| `backend/.venv/bin/python scripts/smoke.py --scenario stage3` | **PASS**, real Vue/chart/FastAPI/SQLite with controlled mock roles |
| Existing `--scenario stage2` browser workflow | **PASS**, chart capture, grounded chat, outage, mobile layout and account isolation remain intact |

The shell lacks npm, so frontend commands invoked the installed package entry
points directly from `frontend/`: `node node_modules/vitest/vitest.mjs run` and
`node node_modules/vite/bin/vite.js build`. As in Stage 2, `node` was the existing
temporary signed copy `/tmp/ist402-stage2-node.qgMM1Y/node`, version 24.22.3.
Smoke commands set `SMOKE_NODE` to it. No dependency, runtime or browser was
downloaded or installed. Hosted CI/Node 22 was not exercised in this stage.

### Expected versus observed

| Scenario | Expected | Observed |
| --- | --- | --- |
| Supported BUY | Frozen close 19, SMA 16/13/up, $1,000 cash; independent approval and Python pass | PASS: final approved, quantity one, no execution authorization |
| Reviewer veto | A safe analyst proposal remains rejected when the independent reviewer vetoes | PASS: reviewer REJECT, Python validation passed, final rejected; veto recorded separately |
| Both agents approve an unsafe proposal | BUY 100 at reference close 19 exceeds $1,000 and configured size one; Python must reject | PASS: analyst BUY 100 and reviewer APPROVE retained; Python reports invalid analyst status, size mismatch and insufficient cash; final rejected |
| HOLD and SELL | Apply the same account/signal/evidence checks to zero-quantity HOLD and supported sales | PASS: API/provider tests cover both actions, insufficient positions and unsupported directions |
| Strict reply validation | Reject coercions, changed identities/quantities, contradictory verdict/reason, unsupported actions and malformed output | PASS: saved `invalid_output` or final Python rejection; malformed replies cannot become approval |
| Freshness and current account | Expired/corrupt context, changed cash/positions/orders or replay cursor must reject, including changes during the await | PASS: initial and post-provider checks fail closed even with an approving reviewer |
| Frozen PNG and corrections | Reuse the same saved image and snapshot after later observations revise current history | PASS: all five browser reviewer calls retain close 19; snapshot retains ten observations while the journal gains an eleventh correction; PNG digest matches vision and review audit |
| Duplicate and conflicting reviews | One canonical attempt per decision; repeat identical requests without another call; reject changed evidence | PASS: two browser retries add no calls, changed vision selection returns 409; concurrent API test starts one provider call |
| Unavailable/timeout/invalid provider | Save distinct terminal failures, omit private exception details, and return the saved failure on retry | PASS: API tests cover 503/504/422; browser displays simulated unavailable and malformed-response outcomes |
| Restart/interruption | Completed audits survive restart; unfinished claims reject without recalling an uncertain provider; late result cannot overwrite recovery | PASS: API restart tests restore exact results and record interrupted receipt as unverified |
| Immutable audits | Reject UPDATE, DELETE and replacement through either unique review identity | PASS: SQL guards and secondary-unique-ID regression checks preserve the audit |
| Read-only account | Review makes no order, fill, cash, share or P&L change | PASS: browser SQLite has zero orders/fills/P&L entries, $1,000 cash, zero shares; API tests compare all account/market rows |
| Visible saved review | Display proposal, reviewer explanation, Python result, timestamps and final status; reload without another model call | PASS: browser reload restores the same review ID; mobile screenshot is readable without page overflow |

The browser recorded five analyst calls and five reviewer calls for five distinct
decisions. The final review statuses were `approved`, `rejected`, `rejected`,
`provider_unavailable`, `invalid_output`. Retrying an approval and a provider
failure did not increase either call count. It exercised a real retained PNG,
with SHA-256 `9e77ecbe73927654ae958e2edf0945002bfed37ed4bb69f6e0c7c4949b5bb427`.
Screenshots show constructed prices and role responses, not live-model evidence.

No final automated check failed. The review panel's desktop and 390px mobile
screenshots were inspected. Saved database/sidecar and report fingerprints, plus
protected branch heads, match before/after verification. The smoke harness stops
its processes and removes disposable databases/browser profiles; cleanup probes
confirm the test loopback ports are closed.

### Limits and remaining work

The reviewer is an independent deterministic mock. The separately configurable
real reviewer remains hard-disabled; live two-role reasoning and model accuracy
are unverified. Free explanations are untrusted interpretations; structured
outputs and Python facts control the result. Existing image provenance limits
remain unchanged.

One canonical attempt per decision includes failed attempts. A new attempt needs
a new analyst decision; the combined `review=true` endpoint creates a new analyst
record per POST. Startup recovery assumes one Uvicorn worker. A previously
approved audit remains a historical result when reloaded, not a renewed freshness
check or execution permission. Future simulated automation must recheck state
inside execution. Automated trading and voice remain unimplemented; no order or
paper-account execution route was added here. No hosted CI result is claimed
because nothing was committed or pushed.

[Stage 3 evidence index](evidence/part4-3/stage3/README.md) ·
[Backend log](evidence/part4-3/stage3/backend-tests.txt) ·
[Frontend log](evidence/part4-3/stage3/frontend-tests.txt) ·
[Build log](evidence/part4-3/stage3/production-build.txt) ·
[Browser and SQLite results](evidence/part4-3/stage3/browser/run-1s164djv/) ·
[Stage 2 regression](evidence/part4-3/stage3/stage2-regression/run-3xam1lb8/) ·
[Preservation checks](evidence/part4-3/stage3/preservation-check.json)

## Private backend environment configuration

On December 3, 2026, prepared an ignored local `backend/.env` with a blank
`OPENAI_API_KEY` and all four model providers set to mock. File permissions are
0600 and Git confirms the private file is ignored and untracked. The public
`backend/.env.example` contains no credential. No actual key value was read,
printed, tested against OpenAI or added to evidence.

The backend already reads process-level OpenAI settings. Since python-dotenv is
not installed, the explicit `backend/.venv/bin/python -m backend.run --reload`
launcher loads the private file without a new dependency. It changes only its
own backend process environment, rejects unsafe file permissions/unknown settings,
and does no shell expansion. Normal app imports and tests do not load that file.

`backend/.venv/bin/python -m pytest backend/tests/test_environment_security.py -q`
passed **10 tests in 0.57s** using only disposable files and noncredential
sentinels. Checks cover private parsing, mock defaults, safe error messages,
backend-only server arguments, and absence of the sentinel in API responses,
SQLite audit payloads and captured logs. A production build with a fake
backend-only environment value passed; that value was absent from client assets
and build output. Publishable-file scanning, including the blank example, found
no OpenAI-key patterns. Vue source has no provider-key access or environment dump.

All real-provider adapters remain hard-disabled. The actual key's validity and
live authentication remain unverified. No dependency was installed, paid call
made, report changed, commit created or push performed.

## Part 4.3 Stage 4 · Automated simulated trading

Verified locally on December 3, 2026, on `part4-3`. All new market prices and
vision/analyst/reviewer replies were constructed offline fixtures in disposable
SQLite databases. Both Yahoo workers were disabled for browser verification;
all four AI providers were mocks. No live AI, paid API or brokerage was used.

### Test results

| Check | Observed result |
| --- | --- |
| Full backend: `backend/.venv/bin/python -m pytest backend/tests -q` | **494 passed in 15.16s**; includes 47 Stage 4 cases and all 447 earlier cases, including private-environment checks |
| Frontend Vitest | **160 passed**, 14 files, **1.21s**; 26 new bot panel/client cases and all 134 earlier cases |
| Frontend production build | **PASS in 1.01s**, 38 modules; JavaScript 349.00 kB / 116.61 kB gzip |
| Stage 4 browser and SQLite checks | **PASS**, final run `browser/run-acoc1c7n`; no uncaught browser errors |
| Stage 3 review browser regression | **PASS**, `review-regression/run-_6bd09cf`; zero orders/fills, read-only review preserved |
| Preservation and credential-pattern checks | **PASS**: report, protected branch heads, HEAD and saved SQLite/sidecars unchanged; private environment ignored/untracked/0600; no detected credential patterns or publishable databases/environment files |
| Test process cleanup | **PASS**: backend/frontend loopback ports for both final browser runs returned connection refused after teardown |

The shell has no npm executable. Installed Vitest/Vite package entry points were
run directly using the existing signed temporary Node 24.22.3 copy,
`/tmp/ist402-stage2-node.qgMM1Y/node`; no package, browser or dependency was
installed. These are the same package commands invoked by `npm test` and
`npm run build`. The browser command was:

```sh
SMOKE_NODE=/tmp/ist402-stage2-node.qgMM1Y/node \
backend/.venv/bin/python scripts/smoke.py --scenario stage4 \
  --output-dir docs/evidence/part4-3/stage4/browser
```

### Expected versus observed

| Scenario | Expected | Observed |
| --- | --- | --- |
| Explicit Start | Do not trade historical candles already completed at Start; process new eligible completed candles once | PASS: Start baseline, repeated discovery and duplicate Start/analyze cases; 11 unique browser steps |
| Frozen chart and roles | Same snapshot/PNG across vision, analyst, independent review and order validation | PASS: actual workstation PNG bytes match SQLite; order ownership links both role audits and immutable snapshot |
| BUY/SELL/HOLD | Require matching crossover and approved action; HOLD/disagreement/veto creates no order | PASS: approved upward BUY/downward SELL filled later; controlled HOLD and reviewer veto created no order |
| Next observed execution | Known signal price, late observation or unrevealed future tape cannot fill | PASS: queue high-water/cursor tests; later eligible raw observation fills; replay handles tied receipt times by arrival order |
| Duplicate/reconnect/restart | No repeated provider calls/orders/fills for the same step; preserve completed accounting | PASS: duplicate analyze adds no model calls; stale executor item cannot refill; backend restart retains exactly three instructor fills and stops unfinished work |
| Stop with pending order | Reject queued bot order before later quote; preserve unrelated manual orders | PASS: fourth browser order rejected by Stop, later price adds no fill; manual-order isolation covered in backend tests |
| Stop with pending model | Stop remains usable, and late reply cannot submit an order | PASS: browser stops while analyst is blocked, releases reply, observes no fifth order or post-Stop candle evaluation |
| Unsafe/stale context | Recheck cash, position, quantity, pending orders, snapshot freshness and generation before queue/fill | PASS: API/execution cases reject changed state and stale/unsafe proposals; no-quote pending order expires |
| Missing image/provider failure | Fail closed on absent/mismatched/timed-out capture, malformed output, unavailability, timeout or interrupted analysis | PASS: terminal skip/interruption audits, no trade; capture expiry also enforced atomically when analyze races the worker |
| Atomic audit | Fill, balance, P&L and bot outcome commit together; ownership/events immutable | PASS: injected audit failure rolls back all fill effects; UPDATE/DELETE/REPLACE ownership guards tested |
| Visible controls/accounting | Show Start/Stop, latest explanations/review/Python result, orders and P&L on desktop/mobile | PASS: browser asserts visible fill prices and balances; desktop and 390px mobile screenshots inspected |

### Instructor accounting example

Both backend and browser verification use a controlled scenario to exercise the
specified accounting, not a claim of strategy profitability. The browser uses
SMA 1/2, a controlled HOLD at an intermediate upward crossover, and an explicit
Stop/new Start changing from selling one share to selling the entire position.
All successful orders still require the matching crossover, independent review
and a later eligible raw price.

| Event | Expected | Observed |
| --- | --- | --- |
| Buy 4 at $100 | $600 cash, 4 shares, $0 total P&L | PASS |
| Value at $110 | $40 unrealized P&L | PASS |
| Sell 1 at $110 | $710 cash, 3 shares, $10 realized / $30 unrealized | PASS |
| Value at $95 | $10 realized / -$15 unrealized / -$5 total | PASS |
| Sell remaining 3 at $105 | $1,025 cash, 0 shares, $25 realized / $0 unrealized | PASS |

Final browser SQLite checks found three filled orders, one additional
Stop-rejected pending order, three stopped runs, 11 unique steps and 86 immutable
events. Exactly one final outcome exists per filled order and links the analyst,
review and resulting account. The retained chart PNG equals its stored image.

### Corrected verification failures

Two intermediate harness failures are retained as evidence. While adding order
expiry coverage, an existing duplicate-fill assertion was accidentally placed in
the new no-fill expiry test; that run had 492 passes and one failure. Moving the
assertion back to its original case and asserting zero expiry fills fixed the
test. The Stage 3 browser regression initially populated an input in the old
document before reload completed. It now waits for the new document and retains
every original assertion. Its rerun passed. Neither failure was treated as a
pass or bypassed; the final automated checks above have no failures.

### Limits and remaining verification

Real-provider calls remain hard-disabled and live AI reasoning/vision accuracy
is unverified. The vision mock reads supplied facts rather than recognizing
pixels; PNG metadata does not cryptographically attest client pixels. This stage
does not separately verify new live Yahoo execution or hosted GitHub Actions.
Nothing was committed or pushed, so no new hosted CI run exists.

This local simulator requires one backend worker and a browser for each new
frozen PNG. Missing captures expire after 30 seconds; older missed candles are
skipped, never traded retroactively. Backend restart stops unfinished work and
requires explicit Start. Account-view changes do not stop an existing run.
Snapshots and maximum live-candle age use the existing 180-second limits.
Successful executions are whole-share full fills with zero fees/slippage, no
liquidity model and no brokerage. Voice remains outside Stage 4.

[Stage 4 evidence index](evidence/part4-3/stage4/README.md) ·
[Changed-file list](evidence/part4-3/stage4/CHANGED_FILES.md) ·
[Backend log](evidence/part4-3/stage4/backend-tests.txt) ·
[Frontend log](evidence/part4-3/stage4/frontend-tests.txt) ·
[Build log](evidence/part4-3/stage4/production-build.txt) ·
[Browser result](evidence/part4-3/stage4/browser/run-acoc1c7n/browser-results.json) ·
[SQLite result](evidence/part4-3/stage4/browser/run-acoc1c7n/database-results.json) ·
[Preservation checks](evidence/part4-3/stage4/preservation-check.json) ·
[Cleanup checks](evidence/part4-3/stage4/cleanup-check.json)

## Part 4.3 Stage 5 · Read-only voice

Verified locally December 3, 2026, on `part4-3`. Instructor Prompt 13 was read;
the owner's no-live/paid-call restriction takes precedence over its requested
live microphone demonstration. All verification below is deterministic offline
testing. **No live conversation was heard, no physical microphone/speaker was
verified, and no OpenAI session was created.**

### Official provider contract

Checked the current official [GPT-Live WebRTC guide](https://developers.openai.com/api/docs/guides/voice-webrtc),
[model](https://developers.openai.com/api/docs/models/gpt-live-1.1),
[session events](https://developers.openai.com/api/docs/guides/live-conversations)
and [delegation guide](https://developers.openai.com/api/docs/guides/live-delegation).
The prepared adapter uses `gpt-live-1.1` and JSON `session` plus WebRTC `transport`
at `/v1/live/sessions`, not a legacy Realtime session format. It keeps the project
key on FastAPI. Responses delegation uses the WebRTC guide's `gpt-5.6-terra`
example with no tools. Browser readiness waits for `session.started`;
transcripts use input/output transcript delta events and audio uses media tracks.
No new package was needed; existing `httpx` handles the gated server exchange.

### Test results

| Check | Observed result |
| --- | --- |
| Full backend: `backend/.venv/bin/python -m pytest backend/tests -q` | **578 passed in 20.17s**, including all 494 earlier cases and 84 new voice cases (59 API/lifecycle/privacy/isolation, 25 provider contract) |
| Frontend Vitest | **208 passed**, 17 files, **1.07s**; 48 new voice cases plus all earlier 160 |
| Production build | **PASS in 790ms**, 42 modules; JavaScript 366.66 kB / 121.86 kB gzip |
| Stage 5 Chrome + SQLite | **PASS**, `browser/run-8wetphcx`; actual rendered UI with injected media/peer/provider doubles, zero uncaught browser errors |
| Existing Stage 4 bot browser regression | **PASS**, `trading-regression/run-lna7in9k`; exactly three fills, $1,025 cash, zero shares, $25 realized P&L |

As in earlier stages, npm is unavailable on PATH. The installed Vitest and Vite
entry points were run through the existing signed temporary Node 24.22.3 copy
at `/tmp/ist402-stage2-node.qgMM1Y/node`. No dependency, browser or runtime was
downloaded/installed. Browser commands set `SMOKE_NODE` to that path and used
`scripts/smoke.py --scenario stage5` / `--scenario stage4` with separate evidence
directories. No GitHub Actions run is claimed because nothing was pushed.

### Expected versus observed

| Scenario | Expected | Observed |
| --- | --- | --- |
| Default mode | Clear offline label, no microphone, peer or provider connection | PASS: mock panel; zero microphone requests before switching to test-only WebRTC mode |
| Context grounding | Selected snapshot, analyst/reviewer, calculated SMA and recorded account state remain separate from interpretations | PASS: saved short SMA 16 / long 13 / upward crossover, BUY proposal, approved review; snapshot and account cutoffs labeled |
| Mock question + follow-up | Answer using the same stored context and identify missing evidence | PASS: SMA/agents answer followed by $1,000 cash, zero shares/fills and explicit unavailable P&L; unknown questions remain unavailable |
| Attempted spoken/text action | Never place orders or change the bot/account | PASS: mock action request refused; unknown/tool-like data-channel events are inert; all protected SQL rows unchanged |
| WebRTC sequence | Mic → tracks/channel → offer/local/ICE → backend answer → remote → `session.started` | PASS with injected browser/provider doubles; no `session.start`, visible transcript fragments, simulated remote playback path |
| Stop and cleanup | Release mic immediately and close tracks/peer/channel/playback/timers, including late startup results | PASS: browser releases all 6 acquired tracks, 6 peers and 6 channels; unit tests cover late permissions/exchange, close acknowledgement and forced cleanup |
| Permission/connection failures | Safe message, no leaked mic or raw provider exception | PASS: denied permission makes no session provider call; failed answer/setup, network interruption, malformed events and timeouts clean up |
| Expiry/context/unmount | Do not silently reconnect or retain old microphone/context | PASS: controlled five-minute expiry; selected-snapshot change and Vue unmount release resources; explicit Start required |
| Immutable context/retries/restart | No later observation/review/account change enters the saved context; no uncertain duplicate provider connection | PASS: API correction/account mutation tests, concurrent requests, cached mock retry, one-shot WebRTC conflict, Stop tombstones and interrupted restart |
| Existing fills/P&L | Explain actual saved simulator outcomes without changing them | PASS: API fixture records a real simulated BUY/fill and $20 valuation, freezes it separately from the earlier market snapshot; before/after trading rows equal |
| Provider boundary/privacy | Keep key/SDP/raw exceptions out of responses/audit; strict response/size limits | PASS: HTTP MockTransport verifies documented JSON/header shape; credential sentinels absent from allowlisted response and saved context/audit; malformed/redirect/error/oversize/timeout cases fail closed |
| Mobile/compatibility | Responsive voice panel; preserve existing bot/decision services | PASS: 390px screenshot without page overflow; full earlier unit suites and Stage 4 browser regression pass |

The browser scenario used seven injected provider calls and seven simulated
microphone requests, including one denial. It verified all 16 protected
market/paper/decision/review/bot tables against saved SQL-value hashes. The
fixture retained ten raw observations/arrival events, two snapshots and one
analyst/review, with zero orders/fills/P&L/bot rows. Only voice audit tables grew.
The separate Stage 4 regression supplies the successful automated execution
compatibility check. Neither scenario used saved private account data.

An initial smoke attempt failed before browser execution because the bundled
signed Node could not load Rollup's native module under macOS library signing.
The retained failure is `run-ka2ux5co`. Reusing the already-existing
signed temporary Node copy resolved the harness startup; no application
assertion was disabled and no dependency/security setting was changed.

Final review also tightened expiry auditing: when an expired creation retry is
rejected, the expiry event is retained outside the rolled-back claim transaction.
A regression test verifies this without requiring an intervening read/question.

The credential scan initially matched explicit synthetic key-shaped strings in
privacy tests. Those sentinels are now assembled from fragments at runtime,
preserving their exact test values and redaction assertions. The final scan has
no matches; all 84 affected voice tests were rerun successfully. The initial
scan (filenames only, no values) and final targeted log remain in evidence.

### Pending live verification and limits

`VOICE_PROVIDER=mock`, `VOICE_LIVE_ENABLED=false` remain defaults. The private
backend environment was not read or changed. The prepared voice adapter alone
has a separate explicit live gate; earlier real analyst/text/vision/reviewer
adapters remain hard-disabled. No paid call or real brokerage was used.

Real speech recognition/synthesis, factual spoken answers, latency, microphone
permission behavior on physical devices, network recovery and provider
availability remain unverified. For an approved future live check, ask the two
Prompt 13 questions about the selected agents and paper account, compare the
actual spoken replies to SQLite, then verify microphone release and
`session.closed`. Record what was actually heard; mock transcripts are not that
evidence.

The five-minute expiry and backend Stop are local controls. The browser attempts
graceful provider closure, but missing acknowledgement is explicitly unconfirmed.
Remote lifetime/final usage/billing, a server watchdog and authenticated public
deployment remain outside this localhost/offline milestone. Prompts do not
guarantee speech factuality; provider interpretations stay labeled unverified.

[Stage 5 evidence index](evidence/part4-3/stage5/README.md) ·
[Changed files](evidence/part4-3/stage5/CHANGED_FILES.md) ·
[Backend](evidence/part4-3/stage5/backend-tests.txt) ·
[Frontend](evidence/part4-3/stage5/frontend-tests.txt) ·
[Build](evidence/part4-3/stage5/production-build.txt) ·
[Voice browser](evidence/part4-3/stage5/browser/run-8wetphcx/browser-results.json) ·
[SQL checks](evidence/part4-3/stage5/browser/run-8wetphcx/database-results.json) ·
[Bot regression](evidence/part4-3/stage5/trading-regression/run-lna7in9k/smoke-result.json) ·
[Preservation](evidence/part4-3/stage5/preservation-check.json) ·
[Cleanup](evidence/part4-3/stage5/cleanup-check.json)

## Part 4.3 Stage 6A · Offline provider verification

Measured December 3, 2026 on `part4-3`. No private environment was loaded, no
OpenAI inference/session was requested, and no paid call or brokerage connection
was made. Real HTTP adapters were exercised through `httpx.MockTransport`;
voice supervision used injected WebSocket doubles. The existing Chrome
regressions use disposable databases and deterministic provider/media fixtures.

| Check | Observed result |
| --- | --- |
| Full backend pytest | **715 passed in 24.83s** |
| Frontend Vitest | **208 passed**, 17 files, **1.05s** |
| Production build | **PASS in 432ms**, 42 modules |
| Part 4.2 trading browser workflow | **PASS** |
| Stage 2 chart/chat browser workflow | **PASS** |
| Stage 3 independent review browser workflow | **PASS** |
| Stage 4 bot browser workflow | **PASS**; three fills end at $1,025 cash / $25 realized P&L |
| Stage 5 voice lifecycle browser workflow | **PASS**; media/provider APIs are doubles, not physical audio |
| Preservation and credential-pattern scan | **PASS**; report, branch heads and private database/sidecars unchanged; no credential patterns or publishable private database/environment files |
| Cleanup | **PASS**; all ten test server ports closed |

Commands were the normal backend pytest command and installed Vitest/Vite entry
points through existing `/tmp/ist402-stage2-node.qgMM1Y/node` (npm is absent on
PATH). Browser checks used `scripts/smoke.py --scenario` for `part4-2`, `stage2`,
`stage3`, `stage4` and `stage5`, with `SMOKE_NODE` set to that same existing Node.
No dependency/browser was installed. No hosted CI run is claimed without a push.

### Expected versus observed

| Scenario | Expected | Observed |
| --- | --- | --- |
| Four real-role wire contracts | Supported named choices, exact model/questions, frozen JSON and actual PNG for image roles | PASS: offline HTTP assertions and strict parsing tests |
| Invalid/refused/duplicate answers | No unsafe response reaches application validation or trading | PASS: safe invalid-output failures; no raw envelopes or private error strings returned |
| Shared quota | Four attempts total, concurrency one, no retries; fifth request rejected before HTTP | PASS: durable guard tests plus full FastAPI integration through analyst, vision, reviewer and chat routes |
| Gate/defaults | Normal mock startup makes no model calls; disabled roles preserve prior behavior | PASS: existing tests and new guard/factory tests |
| Python authority | Model agreement cannot override stale/unsafe account/signal checks | PASS: earlier validation suites retained; integration leaves all paper/market records unchanged |
| Bot stopped | Verification mode rejects Start and prevents discovery, queue and bot fills | PASS: integration checks stop an existing run and reject new Start; existing bot regression still passes outside verification |
| Persistence/accounting | Restart cannot reset quotas or erase uncertain cost; immutable accounting and global lease | PASS: isolated SQLite guard tests, including concurrent admission and recovered voice uncertainty |
| Voice watchdog | Monotonic deadline, server attach/close, no session recreation, bounded events/delegations | PASS with offline sideband/HTTP doubles; Stop, cancellation, late ID, disconnect and restart covered |
| Closure failure | No assumed provider shutdown or refund | PASS: unknown cost/lease remains reserved until server-confirmed closure |
| Privacy | No credentials, SDP, audio, transcripts or raw error bodies in evidence/accounting | PASS: sentinel assertions and final publishable-file pattern scan |

The first full run found one compatibility failure: disabled text/vision
configuration was checked against live-only model rules too early. Factories now
retain disabled behavior when the shared gate is off. A subsequent run found
three disabled-exception expectation mismatches and one integration fixture
inheriting a previous test's literal model setting. Exception classes were made
consistently fail-closed and the live fixture explicitly configures its model.
All assertions remain enabled; the final full run passed. The initial measured
failure log is retained in evidence.

### Readiness and limitations

The implementation is ready for a separately approved, supervised limited test
after API billing/permissions and an enforced provider spending limit are
confirmed. Mock defaults remain selected. No live accuracy, image interpretation,
microphone operation, provider session closure or invoice total is claimed here.

Decisions does not expose `max_output_tokens`. Fixed category/question counts,
payload/response limits and reported usage checks bound what the application
accepts; they are not a provider-side hard token cap. Input bounds are
conservative UTF-8/image estimates, not exact tokenization. Voice delegates have
a supported 256-token cap, but accumulated provider/delegation charges cannot
be guaranteed by local accounting. Unknown voice cost remains the full reserved
budget even after confirmed closure; audit amounts must not be described as an
invoice. A provider outage may prevent remote termination, leaving further live
work blocked. Keep one worker, a disposable database and localhost-only access.

The existing three-action BUY/SELL/HOLD contract and separate `/api/vision`
route remain intentional scope differences from the instructor's five-action,
combined-route wording. No paper or real brokerage capabilities were added.

[Evidence index](evidence/part4-3/stage6/README.md) ·
[Files changed](evidence/part4-3/stage6/CHANGED_FILES.md) ·
[Backend log](evidence/part4-3/stage6/backend-tests.txt) ·
[Frontend log](evidence/part4-3/stage6/frontend-tests.txt) ·
[Build log](evidence/part4-3/stage6/production-build.txt) ·
[Browser summary](evidence/part4-3/stage6/browser-regressions.json) ·
[Preservation](evidence/part4-3/stage6/preservation-check.json) ·
[Cleanup](evidence/part4-3/stage6/cleanup-check.json)

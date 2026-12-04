# Trading Dashboard

**IST 402 — Assignment 4, Part 4.3 Stage 6A, built on Part 4.2**

Repository: https://github.com/Meshal9993/trading-dashboard

The FastAPI backend maintains an AAPL Yahoo Finance WebSocket subscription,
commits raw observations and arrival history to SQLite, calculates candles, and
streams derived states to the Vue dashboard. Select 1m, 5m, 15m, 1h or daily
candles. The free 30-second Yahoo HTTP poller remains a separately labeled fallback.
Unknown volume stays unknown; neither source guarantees real-time exchange prices.
No paid APIs or credentials are used. The dashboard supports read-only arrival-order
replay, two configurable simple moving averages with crossover markers, and a simulated
paper trading account with P&L history. Backtest mode runs the SMA strategy on
saved quote arrivals and shows trades and an equity curve.

See [the current pipeline](docs/design-pipeline.md) and
[verification results](docs/verification.md). The prompt sections below document the individual implementation steps.

## Setup and startup

Requires Python 3.9+ with SQLite support. From the repository root:

```sh
python3 -m venv backend/.venv
source backend/.venv/bin/activate
python -m pip install -r backend/requirements-dev.txt
python -m uvicorn backend.app.main:app --reload
```

For runtime-only installation use `backend/requirements.txt`. Use one server
worker: the poller and WebSocket subscriptions are local to the process.
Startup initializes SQLite and starts one shared subscription and one polling
worker, regardless of client count. The first Yahoo request is asynchronous; the service can be healthy while
the market feed is unavailable.

### Private backend API-key configuration

Backend provider settings already support `OPENAI_API_KEY`. Store it only in
the ignored `backend/.env`, after `OPENAI_API_KEY=`. A safe blank template is
`backend/.env.example`; the private file must have owner-only permissions
(`chmod 600 backend/.env`). Never place a key in Vue, a `VITE_` variable, a URL,
command-line argument, screenshot, or evidence file.

The standard Uvicorn command above reads existing process environment only.
To load the private file without installing a dotenv dependency or exporting
the key into the shell, use this backend-only launcher from the repository root:

```sh
backend/.venv/bin/python -m backend.run --reload
```

The launcher accepts literal `NAME=VALUE` lines with optional matching quotes;
it performs no shell evaluation, interpolation or inline-comment processing.
Existing explicit process settings take precedence. It reads `backend/.env`
only when this launcher runs; normal app imports and tests do not load it.
Restart the backend after changing the private file. The key stays in the
backend process and its reload children; Vue starts separately and never reads
this file. Local `.env` and `.env.*` are ignored by Git; only the blank example
is eligible for version control.

Keep `AI_DECISION_PROVIDER`, `AI_TEXT_PROVIDER`, `AI_VISION_PROVIDER`, and
`AI_REVIEWER_PROVIDER` set to `mock`. Adding a key does not enable a provider:
real providers require the separate Stage 6A verification gate described below.
The local setup does not verify the key's validity or call a paid service.

| Setting | Default | Purpose |
| --- | --- | --- |
| `DATABASE_PATH` | `backend/data/market.sqlite3` | Database file; default is resolved against backend directory |
| `YAHOO_FEED_ENABLED` | `true` | Set `false` to disable HTTP polling |
| `YAHOO_STREAM_ENABLED` | `true` | Set `false` to disable the upstream Yahoo WebSocket; disable both feed flags for offline operation |
| `YAHOO_POLL_SECONDS` | `30` | Seconds between successful polls; minimum 1 |

Relative custom database paths use the process working directory. Startup creates
parent directories and missing schema objects, preserving existing data. Existing
schemas are not migrated automatically; Prompt 06 additively creates its two
new raw-recording tables without replacing the existing candle history.

## Frontend dashboard

Requires Node.js 22.12+ (Node 22 LTS recommended) and npm. Keep the backend running
on port 8000, then open another terminal:

```sh
cd frontend
npm ci
npm run dev
```

Open the Vite Local URL (normally http://127.0.0.1:5173). The development server
proxies HTTP requests and WebSockets to FastAPI. If the backend uses another
address, set `VITE_BACKEND_TARGET` when starting Vite:

```sh
VITE_BACKEND_TARGET=http://127.0.0.1:8001 npm run dev
```

The dashboard includes:

- AAPL OHLC candles in 1m, 5m, 15m, 1h, and 1d views with synchronized volume when known, powered
  by TradingView Lightweight Charts. Chart time, event time, and receipt time are UTC.
- WebSocket updates, revision-aware merging, automatic reconnect with capped
  exponential backoff, a manual reconnect button, and HTTP saved-data fallback.
- Latest observed close (not a live quote), displayed-window change, OHLC readout,
  source, candle age, last successful poll, feed state, and market-session state.
- Loading, empty, disconnected, degraded, unavailable, stale, closed-market, and
  paused-polling states. Previously loaded candles stay visible through interruptions.
- A latest-390/all-received window selector, chart fit control, zoom/pan, and the
  latest five observations in an accessible ledger. All received means candles
  received in this browser session, capped at 2,000; it is not the full database.
- Responsive desktop/mobile layouts and a horizontally scrollable ledger on small
  screens. No simulated prices or demo data are included in the application.

To review saved candles or use Replay without contacting Yahoo, start the backend
with both `YAHOO_FEED_ENABLED=false` and `YAHOO_STREAM_ENABLED=false` and point
`DATABASE_PATH` at a database containing the recorded observations. An open
dashboard retains received candles during a backend interruption. A fresh page
needs the local backend to read SQLite.

### Frontend validation and production build

From `frontend/`:

```sh
npm test
npm run build
npm run preview
```

`npm test` runs Vitest with Vue Test Utils and mocked network/chart dependencies.
Synthetic fixtures exist only in `frontend/tests/`. `npm run build` writes the
production app to ignored `frontend/dist/`. `npm run preview` previews that build
and proxies the backend, normally at http://127.0.0.1:4173. It is a local check,
not a production hosting server.

For production hosting, serve `frontend/dist/` at the site root and reverse-proxy
`/api/`, `/backtest/`, `/paper/`, `/replay/`, `/observations`, `/history`, `/feed/`, `/health`, and `/ws/` to FastAPI on the same origin,
including WebSocket upgrade headers and timeouts that permit the five-second
heartbeat. HTTPS pages automatically use `wss:`. No permissive CORS policy is
needed. Hosting/deployment is outside the current scope.

## Endpoints and inspection

| Endpoint | Behavior |
| --- | --- |
| `GET /health` | Database read health; HTTP 200 or 503 |
| `GET /feed/status` | Feed state, source, market session status, timestamps, data age, retry state |
| `GET /observations` | Latest 390 current AAPL candles and feed status |
| `GET /history` | Calendar-aware history for all five timeframes, with raw, polling, and automatic dataset selection |
| `WS /ws/candles` | Dashboard candle snapshots and updates with provenance, coverage, and feed status |
| `GET /replay/catalog`, `GET /replay/frame` | Recorded ranges and read-only arrival-order playback |
| `WS /ws/market` | Initial snapshot, changed observation batches, status updates |
| `GET /docs` | Interactive HTTP API documentation |

```sh
curl http://127.0.0.1:8000/health
curl http://127.0.0.1:8000/feed/status
curl http://127.0.0.1:8000/observations
```

To inspect the legacy polling WebSocket without a frontend, run this from another
terminal with the virtual environment activated:

```sh
python - <<'PY'
import asyncio
from websockets.asyncio.client import connect

async def main():
    async with connect('ws://127.0.0.1:8000/ws/market', max_size=4 * 1024 * 1024) as socket:
        async for message in socket:
            print(message)

asyncio.run(main())
PY
```

Clients receive `snapshot`, `observations`, and `status` JSON messages. Each
observation includes OHLCV, symbol, source, source event time, first receipt time,
local revision, and inferred candle completion. Clients should upsert by
`(symbol, source, observation_id)` using the highest revision. Reconnect after a
connection loss to receive a fresh snapshot. Slow clients are closed with code
1013 and must reconnect; there is no durable WebSocket replay cursor yet.

## Freshness and Yahoo transport

FastAPI subscribes to Yahoo Finance's AAPL quote WebSocket through
`yfinance==0.2.66`. The backend saves the raw quotes and their arrival order in
SQLite, derives regular-session candles, and sends chart snapshots and updates to
Vue through `/ws/candles`.

An independent HTTP worker polls Yahoo's one-minute chart endpoint every 30 seconds
by default. When the stream is unavailable or stale, the dashboard can display
these separately labeled polling candles or retained history. The two datasets
remain separate.

Stream freshness uses the newest source observation timestamp. Polling freshness
uses the latest provider timestamp. Data older than 180 seconds is stale. Data age
measures time since the reported source observation. Yahoo latency and trade
coverage are unverified. The dashboard shows source and backend receipt times
separately and keeps saved regular-session candles available when the market closes.

## Persistence

`market_observations` stores symbol, source, observation ID, event and receipt
timestamps, OHLC prices, volume, revision, and completion. Its primary key is
`(symbol, source, observation_id, revision)`. The current-observation view selects
the highest revision per identity. Yahoo does not supply chart revision numbers:
changed snapshots get atomic, locally increasing revisions, including when the
candle's inferred completion changes. Exact replays preserve the first receipt.
These versions capture arrival history and cannot prove provider update order.

See [docs/design.md](docs/design.md) for schema and protocol details.

## Tests

```sh
backend/.venv/bin/python -m pytest backend/tests -q
```

Tests use temporary databases, synthetic chart fixtures, HTTPX mocked Yahoo
responses, and in-process WebSockets. External polling is disabled by default in
tests; no test requires network access, API credentials, or payments.

## Structure and Git workflow

Backend entry point: `backend/app/main.py`; adapters and polling: `backend/app/services/`;
SQLite repository: `backend/app/db/`; models: `backend/app/schemas/`; tests:
`backend/tests/`. Frontend entry: `frontend/src/App.vue`; chart:
`frontend/src/components/MarketChart.vue`; protocol and data rules:
`frontend/src/services/`; frontend tests: `frontend/tests/`.

The `part4-2` branch contains the Part 4.2 implementation. The completed Part 4.1
submission is preserved on `main`, and its original report is archived in
[report-part4-1.md](report-part4-1.md).


## End-to-end verification evidence

Actual run outputs, JUnit results, HTTP/WebSocket/SQLite comparisons, screenshots,
and their provenance are indexed in [docs/evidence/part4-1/README.md](docs/evidence/part4-1/README.md).
Verification used separate temporary SQLite files; normal saved application data
was not overwritten. The test-only harness under `backend/tests/evidence/` can
inject a mocked upstream HTTP 503 and replay an actual Yahoo capture. Its control
route must never be deployed with the production entry point.

The final checks traced a genuine Yahoo WebSocket quote through SQLite, candle
calculation, FastAPI WebSocket delivery, and the visible chart. A simulated upstream
interruption verified the polling fallback and recovery. Two offline runs of the
same 69 recorded arrivals produced identical replay results and unchanged SQLite
records.

- [Live streaming and recovery evidence](docs/evidence/part4-1/prompt08/)
- [Final test and replay evidence](docs/evidence/part4-1/prompt09/), including 182
  backend tests, 40 frontend tests, and a successful production build
- [Demonstration video (53.7 seconds)](docs/evidence/part4-1/final-demo.mov)

Part 4.2 evidence includes the SMA, paper trading, P&L, backtest, and offline
verification results, together with the supplied final recording. Its measured
duration is 62.76 seconds. The verification document records its visible
content and limitations. [Part 4.2 evidence](docs/evidence/part4-2/) ·
[Final Part 4.2 video](docs/evidence/part4-2/final-demo.mov) ·
[Recording verification](docs/verification.md#part-42-submission-recording)

## Official Prompt 05 — bounded Yahoo WebSocket check

The approved dependency `yfinance==0.2.66` is included in backend requirements for
the existing Python 3.9 environment. Run this independent backend check:

```sh
backend/.venv/bin/python -m backend.app.services.yahoo_stream \
  --symbol AAPL --timeout 60 --output /tmp/aapl-stream-check.json
```

It captures one genuine quote and records valid arrivals in SQLite by default,
or reports receipt unverified after the deadline. See Prompt 06 below for database
selection and multi-quote capture.
The result distinguishes connection opening, subscription sending, quote receipt,
and cleanup; a missing quote/failure exits with code 1. Source time is Unix epoch
milliseconds, normalized to UTC alongside the distinct backend receipt timestamp.
Reported `day_volume` is cumulative day/session volume, not per-trade volume.

A genuine AAPL quote was verified on November 10, 2026. See
[docs/verification.md](docs/verification.md) for exact data, commands, tests, the
initial cleanup issue and corrected run. This command is a bounded diagnostic.
The dashboard uses the persistent subscription described in Prompt 08.


## Official Prompt 06 — raw WebSocket observation recording

The bounded receiver now persists each accepted quote before reporting capture
success. It records the complete **decoded Yahoo message** (including unknown
source fields), ticker, original source timestamp in the JSON payload, normalized
epoch-millisecond/UTC source time, and backend handler-entry receipt time. It does
not retain the original protobuf bytes or JSON formatting from the network.

Default database: `backend/data/market.sqlite3` (same file as the existing candle
history). Override using `DATABASE_PATH` or the CLI's `--database` option, which
wins over the environment variable. Both FastAPI startup and the capture command
create missing schema objects automatically. To initialize explicitly from the
repository root:

```sh
backend/.venv/bin/python -c "from pathlib import Path; from backend.app.db.database import Database; Database(Path('backend/data/market.sqlite3')).initialize()"
```

Capture up to three valid incoming messages in a disposable file:

```sh
backend/.venv/bin/python -m backend.app.services.yahoo_stream \
  --symbol AAPL --timeout 60 --max-quotes 3 \
  --database /tmp/prompt06-capture.sqlite3 --output /tmp/prompt06-capture.json
```

The capture target counts valid receipts, including duplicates, not distinct
observations. The default target remains one. A deadline before the requested
count produces a nonzero exit even if some quotes were received and recorded;
receipt and recording results are reported separately. Persistence errors are
reported and do not produce a successful capture exit. The serial callback
commits each message before accepting the next, avoiding writes left running
behind a cancelled capture; a SQLite lock may wait up to the 10-second connection
busy timeout in addition to the network deadline and cleanup budget.

- `raw_observations` stores distinct source messages and explicit correction
  versions. Exact decoded-field repeats reuse the observation id.
- `observation_arrivals` stores **every accepted receipt**, including duplicates,
  with an AUTOINCREMENT `arrival_sequence` and its own receipt time. Sort this
  sequence to inspect the original recorded order, not the source timestamps.
- A changed payload at the same source time is a separate observation unless a
  caller supplies an explicit correction target and evidence. The current Yahoo
  adapter does not infer corrections. Earlier versions are retained.
- Readers process nonduplicate arrivals once and apply explicit correction links
  as replacements. The arrival journal also supplies the order for Prompt 09 replay.

See [schema and reader rules](docs/design.md#official-prompt-06--raw-observation-and-arrival-schema)
and [expected/observed verification](docs/verification.md#official-prompt-06--recording-verification).
Prompt 07 calculates candles and volume deltas from this journal. The receiver
counts and ignores invalid or nonquote messages.


## Official Prompt 07 — candles from saved observations

The raw-observation path now has a separate, read-only one-minute calculator:

```sh
backend/.venv/bin/python -m backend.app.services.minute_candles \
  --database /tmp/prompt06-capture.sqlite3 --symbol AAPL \
  --output /tmp/prompt07-candles.json
```

Use an existing database populated by the Prompt 06 receiver. `--database` defaults
to `DATABASE_PATH` or `backend/data/market.sqlite3`; this calculator does not create
or initialize a database. For a specified calculation time add, for example,
`--as-of 2026-11-09T15:01:00Z`. Times must include a timezone and are normalized to UTC.
An empty journal returns empty candle/metadata arrays, not placeholder prices.

Python callers can use `MinuteCandleCalculator(raw_repository).calculate(as_of=...)`
in `backend/app/services/minute_candles.py`. It returns `candles` containing exactly
`timestamp, open, high, low, close, volume` and a separate `metadata` array keyed
by timestamp for completion, volume-known/unknown reasons and observation count.
Candle timestamps are UTC minute starts. Prices use source-time order; duplicate
receipts are skipped and only explicitly linked correction versions replace
older observations. Late arrivals and corrections are reflected on recalculation,
including effects on a following minute's cumulative-volume baseline.

Volume is the sum of nonnegative consecutive cumulative `day_volume` differences,
with a known same-source/exchange/New-York-date baseline in the same or preceding
minute. Missing baselines/counters, resets/regressions, conflicting same-time
counters and missing-minute gaps produce `volume: null`. A verified unchanged
counter with a valid baseline produces numeric zero. No total is invented for
unobserved intervals. The New York date is a conservative daily-counter partition,
not the exchange-calendar/session engine required by Prompt 07A.

`is_complete` means the UTC minute has elapsed at calculation time; it does not
mean the provider can no longer revise it or that every exchange trade was seen.
As-of calculations use only the available arrival-journal prefix and source times
at or before that time, preventing future receipts/corrections from leaking in.

The official constructed example produces `O=100, H=103, L=100, C=101, V=11`,
with forming status before 15:01 UTC and complete status at/after 15:01 UTC.
See [Prompt 07 verification](docs/verification.md#official-prompt-07--one-minute-candle-verification)
for exact inputs, late-arrival results, unknown-volume cases, tests and evidence.

The live dashboard and Replay both use this calculator through the calendar-aware
history service described below.

## Official Prompt 07A — calendar-aware history

Install the updated backend requirements in the existing virtual environment.
`pandas_market_calendars==4.6.1` is pinned for Python 3.9 compatibility. Its offline
NASDAQ calendar alias uses the shared NYSE regular-equity schedule; 2026 closures
and early closes are checked against Nasdaq's official calendar. No paid calendar
API or runtime network lookup is used. Library rules need review when exchanges
announce exceptional closures or change their schedules.

A new, read-only endpoint serves all supported intervals from the same one-minute
snapshot. The existing `/observations` and `/ws/market` contracts are unchanged:

```sh
curl 'http://127.0.0.1:8000/history?symbol=AAPL&timeframe=5m'
curl 'http://127.0.0.1:8000/history?symbol=AAPL&timeframe=1d&as_of=2026-11-09T21:00:00Z'
curl 'http://127.0.0.1:8000/history?symbol=AAPL&timeframe=1h&dataset=polling'
```

| Parameter | Default | Values / purpose |
| --- | --- | --- |
| `symbol` | AAPL | Currently only AAPL is configured |
| `timeframe` | `1m` | `1m`, `5m`, `15m`, `1h`, `1d` |
| `dataset` | `raw` | `raw`: Prompt 07 calculation from saved WebSocket observations; `polling`: saved Yahoo one-minute chart candles |
| `as_of` | Current UTC | Timezone-aware displayed time; only observations/versions received and source-dated by that time are eligible |

Datasets are explicitly selected, never silently combined or swapped. An empty raw
journal returns no candles; use `dataset=polling` to inspect the separate polling
fallback history. Invalid parameters/naive clocks return 422, unavailable SQLite
returns 503. Vite's development/preview proxy forwards `/history` on the same origin.

Intraday buckets begin at the regular-session open (09:30 New York for AAPL),
not the top of each UTC hour. Daily buckets cover one trading session and use its
open as their UTC timestamp. DST, holidays/weekends and early closes come from the
calendar. Session close is exclusive; the final hourly bucket may be only 30
minutes. No missing candles are invented, and gaps never split a daily session.

Each candle still has exactly `timestamp, open, high, low, close, volume`.
Separate metadata includes interval/session bounds, expected/available/complete
minute counts, missing minutes, coverage status, completion and volume status.
Completion and coverage are independent: an ended five-minute interval can have
only three recorded minutes. Known volume is the **sum of available minute volumes**;
partial coverage does not turn that sum into a full-interval trading-volume claim.
Any unknown contributing minute volume yields null; known zero stays zero.

Raw history recalculates corrections/late arrivals at the requested clock before
aggregation. Polling history selects the highest revision actually received by
that clock rather than using today's latest-version view. Recalculation is
read-only; this as-of API is not a Prompt 09 replay player.

See [Prompt 07A verification](docs/verification.md#official-prompt-07a--higher-timeframe-verification)
for the official 3,550-volume example, calendar checks, API tests and evidence.

## Prompt 08 live dashboard API

- `GET /history?symbol=AAPL&timeframe=5m&dataset=auto` selects available raw
  observations or separately labeled polling fallback, with feed status.
- `WS /ws/candles?symbol=AAPL&timeframe=5m` sends authoritative snapshot/candles
  envelopes with completion and coverage metadata, plus five-second heartbeats.
- Explicit `dataset=raw` (default) and `dataset=polling` history remain available.
  Only explicit datasets accept `as_of`; automatic selection uses the current clock.
- Legacy `/observations`, `/feed/status` and `/ws/market` preserve polling contracts.

Timeframe changes request matching history and reconnect the browser subscription.
The backend upstream remains shared and running. Browser disconnection and upstream
unavailability are displayed independently. A failed/stale upstream selects polling
fallback; fresh recovered quotes select raw again without blending the datasets.
Revised old bars are replaced, forming bars update, and new intervals append.

Validation evidence is under `docs/evidence/part4-1/prompt08/`: genuine Yahoo quote
and visible-chart/SQLite comparisons, controlled upstream interruption/recovery,
automated tests and production build. Real quote volume was not safely attributable
to minutes and is shown as unknown. No trade-complete coverage or latency guarantee
is claimed.

## Prompt 09: Replay a saved session

1. Run the backend against the SQLite database containing recorded **raw Yahoo
   WebSocket observations**. For an offline session, disable both external workers:

   ```sh
   DATABASE_PATH=/absolute/path/to/recording.sqlite3 YAHOO_STREAM_ENABLED=false YAHOO_FEED_ENABLED=false \
     backend/.venv/bin/python -m uvicorn backend.app.main:app
   ```

2. Start Vue with `npm run dev` from `frontend/`, open the dashboard and select
   **Replay**. Select the saved symbol and inclusive UTC receipt range (ISO strings
   must include `Z` or an offset). Only AAPL is supported today.
3. Click **Load / restart replay**, then **Play replay** or **Next observation**.
   Pause as needed. The chart is explicitly labeled Replay and displays its clock,
   source timestamp, original receipt, durable arrival number and progress.
4. Change timeframe to recalculate the same arrival position. Restart to repeat the
   selection. Select **Live dashboard** to return to current feed behavior.

Replay is read-only. It processes original receipt order, including late source
observations, duplicate receipt events and identifiable revisions. It uses the same
candle calculator as live mode, with only the journal prefix revealed so far.
Pre-range context supplies volume baselines, correction chains and prior prices
within touched intervals; no later revision can leak into an earlier step. Unknown
volume stays unknown. A completed playback can still end with a forming candle.

Playback uses fixed 300 ms steps plus request time rather than original gaps.
The replay clock advances with recorded receipts (monotonic if the recorded system
clock moved backward). It does not use the current wall clock. This is recorded
history, never a real-time feed. Empty ranges display a clear message. Saved polling
bars alone do not constitute a raw observation replay recording.

Read-only APIs: `GET /replay/catalog`, `GET /replay/frame` with `symbol`, `start`,
`end`, `timeframe`, `cursor`, `high_water`, `advance`. The initial response freezes
the run's high-water arrival boundary. A new run can select a fresh boundary.
For deployment, proxy `/replay/` to FastAPI alongside the other API paths.

See [verification](docs/verification.md) and `docs/evidence/part4-1/prompt09/` for
real offline replay, two identical 69-step runs, SQL OHLC/unknown-volume checks,
unchanged full-record hashes/counts, screenshots and automated tests.

## Prompt 09A: Simple moving averages

Set the short and long SMA periods in the chart controls and apply them. The
default periods are 9 and 21. Enter whole numbers from 1 through 2,000 with the
short period smaller than the long period. An upward or downward marker shows
where the short SMA changed sides relative to the long SMA.

The Python backend uses completed candle closes for the selected timeframe.
Each line starts once its own window has enough completed candles. Missing
intervals add no observations. Forming candles have no confirmed averages or
signals. Replay uses the candles and revisions available at its current cursor.
Changing the periods in Replay recalculates that position.

The instructor's 2/3-period example uses the closes 13, 10, 7, 13, 19, 7, 1.
It crosses up at the fifth candle (16 and 13) and down at the seventh (4 and 9).
See [Prompt 09A verification](docs/verification.md#prompt-09a--simple-moving-averages)
for the per-candle results, replay comparison, and browser evidence.

## Prompt 09C · Paper trading

The local **Paper trading** panel starts with $1,000 in simulated cash and no
AAPL shares. Enter a whole-share quantity and select **Buy** or **Sell**.
**Close Position** sells all shares held when the order executes. The order
history shows pending, filled, and rejected orders alongside fill prices and
source times. Leaving an existing position alone requires no order.

In the live dashboard, an order waits for an eligible AAPL quote newly received
by the Yahoo WebSocket. Older quotes and HTTP polling history are available to the
chart. They cannot fill pending orders. Fills use the observed quote price with
zero fees. Cash and shares are validated against that price at execution.
If the first submission response is lost, **Retry order request** reuses the
same request ID.

For simulated orders against saved data, check **Enable paper trading for
this replay** before loading a range. Each load or restart opens a separate
$1,000 account. Use **Next observation** to step through the selection and
fill orders only as quotes are revealed. Regular Replay remains read-only.

Balances, orders, and fills persist in SQLite. See [paper execution design](docs/design-pipeline.md#prompt-09c--simulated-order-execution)
and [verification](docs/verification.md#prompt-09c--paper-trading).

## Prompt 09D · Paper performance

The **Paper performance** section shows average cost per share, cumulative
realized P&L, unrealized P&L, and total P&L. Its history lists the cash and share
balances, source, price, and time for each recorded event. A fill uses its quoted
price. While a position is open, the completed AAPL one-minute candle close
supplies additional valuations. Changing the chart timeframe leaves that
valuation interval fixed. If the latest price is missing or older than 180
seconds on the live or replay clock, the open-position unrealized and total P&L
show **Unavailable**. Earlier history stays visible.

[Accounting and valuation design](docs/design-pipeline.md#prompt-09d--paper-valuation) ·
[Instructor example and restart check](docs/verification.md#prompt-09d--paper-profit-and-loss)

## SMA crossover backtesting

Select **Backtest**, choose AAPL and an inclusive New York date range, then enter
the starting cash and short and long SMA periods. **Run backtest** uses the
recorded Yahoo WebSocket quote arrivals in the configured SQLite database. A
range requires saved quotes on the selected dates. The strategy starts with
cash and builds both SMA windows from completed one-minute candles in the range.

At an upward crossover the strategy queues a buy for one whole share when flat.
At a downward crossover it queues a close when invested. A pending order waits
for the next eligible later quote. The simulator uses its observed price with
zero fees and zero slippage. Missing minutes occupy no SMA slots. The simulator
freezes each candle at its decision boundary, and ignores later receipts and
corrections to that candle. The clock stops at the last recorded receipt in the
selection. An unfinished final minute contributes no signal, and an open
position is valued at the latest recorded fill or completed close.

The results show signals, orders, fills, P&L, and the equity curve. Runs use a
fresh virtual account and are repeatable for the same inputs and saved tape.
[Execution and accounting design](docs/design-pipeline.md#sma-crossover-backtesting) ·
[Hand calculation and browser verification](docs/verification.md#sma-crossover-backtest-verification)

## Offline verification

With the backend and frontend dependencies from setup already available, run
this command from the repository root on macOS or Linux. The smoke test also
requires Node 22.12 or newer and a locally installed Chrome or Chromium.

```sh
backend/.venv/bin/python scripts/smoke.py
```

The command starts FastAPI and Vue on temporary local ports, opens a headless
browser with a fresh profile, and checks SMA lines and settings, paper order
execution, P&L, and a repeatable backtest. It uses a disposable SQLite database,
with both Yahoo feed workers disabled. It stops the browser and servers on
exit and compares the saved database files before and after the test.

The command prints the path to a fresh folder under `artifacts/smoke/` with
logs, assertions, and screenshots. Use `--output-dir PATH` for a different
location. If needed, point `SMOKE_NODE` or `SMOKE_CHROME` to an installed
executable.

Chrome has a separate 45-second startup deadline. Dashboard checks retain their
12-second deadlines. Each run also saves `chrome-startup.json` with the executable,
version, and startup timing, plus the complete Chrome stderr in `chrome.log`.

GitHub Actions runs the backend tests, frontend tests, production build, and
browser smoke test on each push and pull request. The workflow saves logs and
screenshots in its `verification-evidence` artifact. See the
[verification results](docs/verification.md#final-part-42-offline-verification).

## Part 4.3 Stage 1 · Frozen decision analysis

Stage 1 adds a backend-only, analysis-only decision API. It writes immutable
snapshots and decision audit records; it never creates an order, changes cash or
shares, or records P&L. Every decision response has `read_only: true` and
`execution_eligible: false`, including a valid proposal. Stage 2 adds chart-image
analysis and grounded chat below; Stage 3 adds independent review. Automation and voice remain later stages.

The default provider is `mock` / `deterministic-v1`, a reproducible strategy stub,
not a live AI model. It proposes `BUY` for an affordable upward crossover, `SELL`
for a downward crossover with sufficient shares, and otherwise `HOLD`. This
milestone supports only these three actions; Prompt 10's `wait` and `close`
choices are outside the current requested contract. The configured whole-share
order size is frozen with the snapshot. `HOLD` always has quantity zero.

First create a snapshot independently of the model request:

```sh
curl -X POST http://127.0.0.1:8000/api/decision-snapshots \
  -H 'Content-Type: application/json' \
  -d '{"symbol":"AAPL","account_id":"live","timeframe":"1m","short_period":3,"long_period":5,"order_quantity":1}'
```

Copy the returned `snapshot_id`, then request a decision and inspect the saved
evidence. Replace the placeholders below with the returned IDs:

```sh
curl -X POST http://127.0.0.1:8000/api/decisions \
  -H 'Content-Type: application/json' \
  -d '{"snapshot_id":"<snapshot_id>"}'
curl 'http://127.0.0.1:8000/api/decision-snapshots/<snapshot_id>'
curl 'http://127.0.0.1:8000/api/decisions/<decision_id>'
```

Snapshot creation requires saved raw Yahoo WebSocket observations for completed
AAPL regular-session candles, warmed SMA windows, and full interval coverage in
the active long window. Unknown volume remains `null` and is allowed. The latest
completed interval must be no more than 180 seconds old on the account's decision
clock. Saved old data can be analyzed through an existing paper-replay account:
use its UUID instead of `live` after loading/advancing that replay. Snapshot
eligibility does not claim that the current Yahoo connection is available.

Snapshots expire 180 seconds after creation. Expiry, changed cash/positions/orders,
or an advanced replay account invalidates the request; eligibility is checked
before and after the provider call. Live-account candle age is also rechecked
against the 180-second limit, independently of snapshot expiry. Later market revisions leave existing
evidence unchanged. Snapshot IDs are SHA-256 hashes of the canonical frozen
context, including creation time; the ID stays stable for that stored record,
not across requests made at different clocks.

`AI_DECISION_PROVIDER=mock` is the default. `AI_DECISION_PROVIDER=openai` prepares
backend-only settings (`AI_DECISION_MODEL`, `AI_DECISION_TIMEOUT_SECONDS`, optional
`OPENAI_API_KEY`) but deliberately returns `provider_unavailable`: Stage 1 has no
live HTTP model implementation or enable switch. No key is needed for mocks and
none belongs in Vue. No additional dependency was installed.

Success uses HTTP 201. Invalid model output, unsafe proposals and incomplete
inputs use 422; missing snapshots/accounts use 404; stale snapshots use 409;
provider unavailability uses 503 and timeout uses 504. Saved results distinguish
provider explanation from backend facts and validation errors. See
[snapshot and audit design](docs/design.md#part-43-stage-1-decision-evidence) and
[decision pipeline](docs/design-pipeline.md#part-43-stage-1--analysis-only-decisions).

## Part 4.3 Stage 2 · Frozen chart analysis and grounded chat

The **AI evidence workspace** uses immutable Stage 1 snapshots. Choose **Freeze
latest completed snapshot**, or load an existing snapshot/decision ID. The panel
shows the saved source, cutoff, completed candle, SMA values, Python crossover,
cash and shares. Its separate workstation chart stays frozen when the live feed
or dashboard settings change. **Request decision** preserves Stage 1's strict
freshness and validation rules.

**Ask about chart** exports the actual frozen Lightweight Charts canvas, with
its candles, volume, SMA lines and crossover markers. The PNG adds visible
symbol, timeframe and cutoff labels, preserves TradingView attribution, and
embeds the matching snapshot metadata. The panel shows the submitted image and
the three named vision answers beside the verified Python facts. A changed,
forming or future candle, mismatched SMA, invalid image or conflicting visual
claim produces an explicit failure instead of execution authorization.

**Ask saved context** answers questions about the selected snapshot's recorded
observations, SMA signal, paper orders, P&L and linked decision. Observation
context includes the receipt count and latest five original records. Verified answers
are generated from saved facts with validated evidence references. Provider
interpretations are labeled separately. Unsupported questions report missing
evidence; chart analysis and chat never create orders or change cash, positions
or P&L. Earlier snapshots remain available for read-only image/chat analysis
after expiry, while the Stage 1 decision request still rejects stale context.

| Endpoint | Purpose |
| --- | --- |
| `POST /api/vision` | Accept `{snapshot_id, image_data_url}` and save PNG analysis linked to frozen context |
| `GET /api/vision/{analysis_id}` | Read the saved analysis and verified facts |
| `GET /api/vision/{analysis_id}/image` | Retrieve its saved PNG |
| `POST /api/chat` | Accept `{snapshot_id, question, decision_id?, vision_id?}` for read-only grounded Q&A |
| `GET /api/chat/{message_id}` | Read the saved question, answer and evidence references |

Successful POSTs return 201. Missing saved context returns 404; invalid images,
snapshot mismatches, ungrounded or malformed answers return 422; size limits use
413; provider unavailability and timeout use 503 and 504. These responses leave
the selected simulated account untouched.

For example, replace the snapshot ID with one returned by Stage 1:

```sh
curl -X POST http://127.0.0.1:8000/api/chat \
  -H 'Content-Type: application/json' \
  -d '{"snapshot_id":"<snapshot_id>","question":"What does the SMA signal show?"}'
```

The browser sends a `data:image/png;base64,...` URL for vision. The backend checks
PNG structure, checksums, bounded decompression and matching snapshot metadata.
Limits are 2 MiB of PNG bytes, 4,096 pixels per dimension, 32 MiB decompressed
scanlines and a 3 MiB vision request body. Only non-interlaced 8-bit RGB/RGBA PNGs
are accepted. Client-supplied pixels are not cryptographically attested: metadata
matching verifies the declared context, while the workstation capture path and
browser tests establish how the application rendered it.

Text and vision providers are independently configured. Both default to mocks:

| Setting | Default |
| --- | --- |
| `AI_TEXT_PROVIDER`, `AI_VISION_PROVIDER` | `mock` |
| `AI_TEXT_MODEL`, `AI_VISION_MODEL` | `gpt-6-luna` for the disabled OpenAI configuration |
| `AI_TEXT_TIMEOUT_SECONDS`, `AI_VISION_TIMEOUT_SECONDS` | `5`, bounded to 0.05–30 seconds |
| `AI_TEXT_API_KEY`, `AI_VISION_API_KEY` | Optional backend-only keys; fall back to `OPENAI_API_KEY` |

The text mock selects evidence topics and deterministic templates. The vision
mock receives the PNG but mirrors saved Python facts; it **does not perform
visual recognition**. Selecting `openai` constructs a hard-disabled adapter with
no HTTP implementation or enable switch. No key is needed for offline operation,
and no model key belongs in Vue. No dependency download is required by Stage 2.

Run the separate offline Stage 2 browser scenario using the existing prerequisites:

```sh
backend/.venv/bin/python scripts/smoke.py --scenario stage2
```

It uses disposable market/account fixtures, mocked providers and an isolated
browser. Live vision/text accuracy remains unverified. See
[Stage 2 design](docs/design-pipeline.md#part-43-stage-2--frozen-vision-and-grounded-chat)
and [verification](docs/verification.md).

## Part 4.3 Stage 3 · Independent agent review

After requesting or loading a saved analyst decision, use **Review decision** in
the AI evidence workspace. The panel shows the analyst proposal, independent
reviewer verdict/explanation, Python validation and final recorded status.
**Reload saved review** retrieves the audit without calling either provider.
Well-formed proposals rejected by the analyst's Python checks remain inspectable
so an approving reviewer cannot conceal an unsafe BUY or SELL.

The reviewer receives the same immutable snapshot, original analyst output and
supporting facts. If a valid matching chart analysis is selected, its exact saved
PNG and named answers accompany the request. Python independently revalidates
the snapshot digest, completed candles, SMA calculations, evidence, quantities,
cash, positions and freshness before and after the reviewer call. An approval
requires both an approving reviewer and successful Python checks. A veto can
reject a proposal whose Python facts are otherwise valid.

Every result stays `read_only: true`, `execution_eligible: false`. Approved here
means a recorded review outcome; it creates no order or current execution
authorization. Cash, shares, fills and P&L are unchanged by review.

| Endpoint | Behavior |
| --- | --- |
| `POST /api/reviews` | Review `{decision_id, vision_id?}` against its saved snapshot |
| `GET /api/reviews/{review_id}` | Retrieve the recorded review |
| `GET /api/decisions/{decision_id}/review` | Retrieve the decision's canonical review |
| `POST /api/decisions` with `review: true` | Create an analyst decision, then run its separate review |
| `GET /api/decisions/{decision_id}` | Include its completed review when one exists |

```sh
curl -X POST http://127.0.0.1:8000/api/reviews \
  -H 'Content-Type: application/json' \
  -d '{"decision_id":"<saved decision UUID>"}'
```

The optional combined request is
`{"snapshot_id":"<snapshot ID>","review":true,"vision_id":"<optional saved analysis UUID>"}`;
omit `vision_id` without chart evidence. Existing requests without `review`
retain the analyst-only behavior. Each combined POST creates a new analyst
decision; retry a known decision through `/api/reviews` to avoid another analyst
call.

One durable claim binds each decision to one review attempt and its selected
vision ID. Identical retries return the same outcome, including saved provider
failures, without another reviewer call. Concurrent requests or changed evidence
return 409. Use a new analyst decision for a fresh attempt. Startup marks
unfinished claims interrupted/rejected without repeating an uncertain model
call. Continue using one Uvicorn worker; multi-worker review coordination is not
implemented. Recorded approvals are historical: future automation must recheck
eligibility immediately before simulated execution.

Review outcomes use 201, including reviewer vetoes and Python rejections.
Malformed reviewer replies use 422; unavailable providers use 503; timeouts use
504; interrupted/in-progress/conflicting requests use 409; unknown decisions use
404. GET returns the completed audit regardless of its original POST status.

`AI_REVIEWER_PROVIDER=mock` is the default (`independent-rules-v1`). It runs
independent deterministic checks rather than invoking the analyst's validator.
Prepared OpenAI settings are `AI_REVIEWER_MODEL`, `AI_REVIEWER_API_KEY` (or
`OPENAI_API_KEY`) and `AI_REVIEWER_TIMEOUT_SECONDS` (5 seconds, bounded to
0.05–30). Selecting `openai` remains hard-disabled; no live HTTP implementation
or paid request is enabled. These mocks do not verify live model reasoning.

Run the offline browser scenario with the existing prerequisites:

```sh
backend/.venv/bin/python scripts/smoke.py --scenario stage3
```

See [review design](docs/design-pipeline.md#part-43-stage-3--independent-review),
[schema](docs/design.md#part-43-stage-3-review-audit), and
[Stage 3 evidence](docs/evidence/part4-3/stage3/README.md).

## Part 4.3 Stage 4 · Automated simulated trading

The **Automated paper trading** panel uses the selected simulated account,
timeframe and short/long SMA periods. Set **Buy shares**, **Sell shares** (or
**Sell entire position**), then click **Start simulated bot**. Start records the
current completed-candle boundary; it does not trade the history already on
screen. Only newly completed candles are considered. Stop before changing an
active run's settings. **Stop simulated bot** cancels pending bot orders and
blocks late model replies from submitting an order. Existing manual paper
orders retain their behavior.

For each eligible candle the panel renders a separate frozen workstation chart
and automatically captures its PNG. The backend links this image to the saved
snapshot, then calls the mock vision provider, analyst and independent reviewer.
A BUY requires an upward crossover and a validated, approved BUY; a SELL
requires a downward crossover and a validated, approved SELL. HOLD, disagreement,
vetoes, unsafe quantities, missing evidence and provider failures skip the candle.
Stage 1–3 decision/review endpoints remain read-only. Only an explicitly started
Stage 4 run can queue an order through the existing simulated paper service.

Orders wait for the next eligible observed price after submission. Python
rechecks cash, shares, pending orders, evidence, snapshot age and Stop generation
inside the fill transaction. Successful orders are full simulated fills; no fees,
slippage, short sales or brokerage connections are modeled. Cash and P&L use the
existing weighted-average accounting. The panel shows audit reasons, analyst and
reviewer explanations, orders, cash, positions and P&L.

| Endpoint | Behavior |
| --- | --- |
| `POST /api/bot/start` | Idempotent Start with UUID `request_id`, account, timeframe, SMA periods and whole-share quantities |
| `POST /api/bot/runs/{run_id}/stop` | Persist Stop and reject pending bot orders |
| `GET /api/bot/status?account_id=live` | Run, recent candle outcomes, pending frozen snapshot and account state |
| `POST /api/bot/steps/{step_id}/analyze` | Submit the actual matching PNG as `image_data_url`; run the audited analysis/review/queue pipeline once |
| `POST /api/bot/steps/{step_id}/capture-failure` | Record a failed/unavailable/mismatched capture without an order |

Example Start request (a newly generated UUID is needed for each new run):

```json
{
  "request_id": "c74d8a03-a5a0-47bc-a116-e2dcc16b2d32",
  "account_id": "live",
  "symbol": "AAPL",
  "timeframe": "1m",
  "short_period": 3,
  "long_period": 5,
  "buy_quantity": 1,
  "sell_quantity": 1,
  "sell_all": false
}
```

Keep one backend worker and an open dashboard for chart capture. Missing capture
times out after 30 seconds; older missed candles are audited as skipped rather
than traded using newer context. Snapshot expiry and maximum live-candle age
remain 180 seconds. Pending bot orders expire even if no quote arrives. Backend
restart/shutdown stops runs and rejects uncertain pending bot work; use an
explicit new Start to resume. Reconnection alone never starts a run. Candle
deduplication persists across restarts for the same account, SMA strategy,
symbol, timeframe and candle timestamp, including previously skipped candles.

All four AI provider defaults remain `mock`; real-provider adapters are still
hard-disabled. No live AI accuracy, trading profitability or paid-provider
integration is claimed. Test prices and provider controls exist only in tests.

```sh
backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python scripts/smoke.py --scenario stage4
```

The smoke command uses disposable SQLite/browser state, disables both Yahoo
workers and verifies fills and audits against SQLite before cleanup. See
[Stage 4 design](docs/design-pipeline.md#part-43-stage-4--automated-simulated-trading),
[verification](docs/verification.md#part-43-stage-4--automated-simulated-trading)
and [saved evidence](docs/evidence/part4-3/stage4/README.md).

## Part 4.3 Stage 5 · Read-only voice

Freeze/load a snapshot in **AI evidence workspace**, optionally load its saved
analyst decision/review, then use **Start voice session** in the voice panel.
**Stop voice session** ends local voice activity. Changing the selected evidence
or unmounting the panel also releases the microphone and connection. Voice has
no order tools, paper-account writer or bot-control dispatcher.

The default is **Mock voice · no audio or provider connection**. It requests no
microphone permission and performs no speech recognition/synthesis. Enter a mock
saved-context question to verify grounded answers and follow-up questions. These
text checks do not establish that live audio works.

The prepared live path follows the official [GPT-Live WebRTC guide](https://developers.openai.com/api/docs/guides/voice-webrtc):
`gpt-live-1.1`, backend JSON exchange at
`https://api.openai.com/v1/live/sessions`, and an SDP answer returned to Vue.
The project key stays in backend `OPENAI_API_KEY`; no standard/ephemeral key is
returned to Vue. Audio uses WebRTC media tracks; `oai-events` carries lifecycle
and transcript events. The browser waits for `session.started` and never sends
`session.start` for WebRTC. Spoken captions remain model interpretations.

| Setting | Default | Purpose |
| --- | --- | --- |
| `VOICE_PROVIDER` | `mock` | `openai` selects the independently gated GPT-Live adapter |
| `VOICE_LIVE_ENABLED` | `false` | A second explicit gate for live session creation |
| `OPENAI_API_KEY` | unset | Backend-only project key; needed only for approved live verification |

Leave both voice settings at their defaults until live testing is separately
approved. No live call was made for Stage 5. The live adapter uses existing
`httpx`; no SDK/dependency installation is needed. Its Responses delegation uses
the guide's `gpt-5.6-terra` example with an empty tool list and `tool_choice=none`.
The four earlier analyst/text/vision/reviewer adapters remain hard-disabled.

Voice freezes the selected market snapshot, analyst/reviewer audit and recorded
account activity once at session creation. The market cutoff and the later
account-record capture time are labeled separately; subsequent fills, revisions
or reviews do not silently update that voice session. A new session is required
for newer evidence. Context includes the latest 30 saved orders/fills and latest
recorded P&L, with counts/truncation and missing valuations explicit.

| Endpoint | Behavior |
| --- | --- |
| `GET /api/voice/config` | Provider/mode gates and local five-minute limit; no credentials |
| `POST /api/voice/sessions` | `{request_id, snapshot_id, decision_id?, sdp?}`; freeze context, exchange an enabled WebRTC offer or start the mock |
| `GET /api/voice/sessions/{request_id}` | Local lifecycle and frozen evidence |
| `POST /api/voice/sessions/{request_id}/stop` | Idempotent local Stop, including an in-flight or not-yet-created request |
| `POST /api/voice/sessions/{request_id}/question` | Deterministic grounded text simulation for active mock sessions only |

Use localhost or HTTPS for microphone access. Start requests permission only
for explicitly enabled provider audio. Denial, startup timeouts, interruptions,
expiry and Stop release local tracks/peers/audio. Autoplay denial exposes a
**Play voice audio** control. Session duration is capped locally at five minutes;
backend restart interrupts local sessions and requires a new Start. The browser
attempts `session.close`; missing `session.closed` is labeled unconfirmed rather
than claiming remote finalization. Backend Stop alone is a local audit, not a
provider-side termination guarantee. Deployment authentication and a server-side
provider watchdog are outside this localhost milestone.

```sh
backend/.venv/bin/python scripts/smoke.py --scenario stage5
```

This offline scenario uses a disposable database and injected microphone/WebRTC
doubles. Real microphone/speaker quality, spoken factual accuracy, provider
availability and remote close/billing behavior remain pending approved live
verification. See [design](docs/design-pipeline.md#part-43-stage-5--read-only-voice),
[verification](docs/verification.md#part-43-stage-5--read-only-voice) and
[evidence](docs/evidence/part4-3/stage5/README.md).

## Part 4.3 Stage 6A · Guarded real-provider adapters

This section supersedes earlier stages' statements that real adapters are
unimplemented. **Default operation still uses mocks. No paid/live verification
has been performed.** Real analyst, independent reviewer, text-topic and vision
adapters now use OpenAI's supported `gpt-6-luna` Decisions API. They submit named
choices, parse exact answer names/types, and return only application fields.
Python supplies configured quantities, evidence references and factual
explanations; it still rejects unsafe, stale or contradictory proposals. The
model does not generate the factual explanations displayed as Python facts.

Both provider selection and a separate live-verification gate are required.
Keep these defaults until a separately approved live test:

| Setting | Default / requirement |
| --- | --- |
| `LIVE_VERIFICATION_ENABLED` | `false` |
| `LIVE_VERIFICATION_RUN_ID` | Unset; enabled mode requires an explicit UUID |
| `AI_DECISION_PROVIDER`, `AI_REVIEWER_PROVIDER`, `AI_TEXT_PROVIDER`, `AI_VISION_PROVIDER` | `mock`; independently selectable as `openai` |
| Real nonvoice model | `gpt-6-luna` only |
| `VOICE_PROVIDER`, `VOICE_LIVE_ENABLED` | `mock`, `false`; both voice flags and the common verification gate are required |
| `DATABASE_PATH` | Enabled verification must use a separate disposable copy, never the default saved workstation database |

The explicit backend launcher accepts these settings without changing the
private file or mock defaults. No key belongs in command arguments or Vue.
One Uvicorn worker is required. Verification mode disables both Yahoo workers
and refuses bot Start, discovery, order queueing and bot fills. Startup stops
unfinished bot work. Manual paper trading remains separately simulated.

`GET /api/live-verification/status` exposes safe counters and reservation-based
cost estimates, never credentials/content. SQLite preserves a maximum of four
nonvoice HTTP attempts and one voice-session attempt per run UUID across
restarts. One global active lease across roles/run IDs rejects concurrent work
rather than queueing it. Failed/cancelled attempts count; there are no automatic
HTTP retries. Unknown usage retains its reservation. Unconfirmed remote voice
closure retains the global lease and prevents additional paid requests.

Nonvoice inputs use a conservative local bound of 131,072 units derived from
serialized UTF-8 bytes, image bytes and an envelope allowance. Responses are
limited to 64 KiB, fixed named categories and reported output usage at most 256
tokens. **Decisions has no numeric `max_output_tokens` request parameter:** these
are local admission/response checks, not an upstream hard token guarantee.
Actual token usage is validated and logged. Input/image accounting is a
conservative estimate, not a model tokenizer or an invoice. Cache writes are
disabled. Monetary accounting reserves up to $1 per run, with conservative
Decisions estimates and unknown voice cost explicitly retained as a reservation.
Provider-side enforced spend limits must still be configured before live use.

Real voice now attaches a server-side GPT-Live control WebSocket before returning
the SDP answer. It uses a monotonic 60-second deadline, at most three delegation
starts, 256 control events, and 256 output tokens per delegated response. Media
and transcript fragments are discarded by the monitor. Stop, shutdown, failure
and restart recovery attempt remote closure; only `session.closed` confirms it.
No audio, SDP or transcript is saved. Duration usage is retained, while exact
delegated billing remains unknown unless independently accounted. A disconnected
provider cannot be guaranteed terminated; its unknown reservation stays blocked.

Use existing offline commands; they never load private `.env` or contact OpenAI:

```sh
backend/.venv/bin/python -m pytest backend/tests -q
backend/.venv/bin/python scripts/smoke.py --scenario stage4
backend/.venv/bin/python scripts/smoke.py --scenario stage5
```

See [design](docs/design-pipeline.md#part-43-stage-6a--guarded-provider-verification),
[verification](docs/verification.md#part-43-stage-6a--offline-provider-verification)
and [Stage 6 evidence](docs/evidence/part4-3/stage6/README.md). Existing BUY/SELL/HOLD
and separate `/api/vision` contracts are preserved; this does not claim literal
five-action compliance with every instructor prompt.

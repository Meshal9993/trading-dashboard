<script setup>
import { computed, nextTick, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import MarketChart from './MarketChart.vue'
import { createBotClient, validBotSettings } from '../services/botClient'

const props = defineProps({ accountId: { type: String, default: 'live' }, timeframe: { type: String, default: '1m' },
  smaPeriods: { type: Object, default: () => ({ short: 3, long: 5 }) } })
const api = createBotClient()
const status = shallowRef(null)
const buyQuantity = ref(1), sellQuantity = ref(1), sellAll = ref(false)
const startBusy = ref(false), stopBusy = ref(false), captureBusy = ref(false)
const stopRequested = ref(false)
const error = ref(''), stopError = ref(''), captureError = ref('')
const startRetry = shallowRef(null)
const frozen = shallowRef(null), chart = ref(null), capturedPng = ref('')
const processed = new Set()
let generation = 0, readVersion = 0, captureVersion = 0, controlVersion = 0, timer, stopped = false
let readController, analyzeController, startController, stopController
const run = computed(() => status.value?.run)
const running = computed(() => run.value?.state === 'running')
const account = computed(() => status.value?.account)
const steps = computed(() => status.value?.steps ?? [])
const latestStep = computed(() => [...steps.value].sort((a, b) => Date.parse(b.updated_at || b.created_at) - Date.parse(a.updated_at || a.created_at))[0])
const money = value => value == null ? 'Unavailable' : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(value / 1_000_000)
const observations = computed(() => (frozen.value?.candles ?? []).map(candle => ({ ...candle,
  event_time: candle.timestamp, observation_id: candle.timestamp, revision: 0, is_complete: true })))
const sma = computed(() => frozen.value ? { short_period: frozen.value.sma.short_period,
  long_period: frozen.value.sma.long_period, points: frozen.value.sma_points } : null)
const settingsChanged = computed(() => running.value && (run.value.config.timeframe !== props.timeframe ||
  run.value.config.short_period !== props.smaPeriods.short || run.value.config.long_period !== props.smaPeriods.long))

function immutable(value) {
  const copy = JSON.parse(JSON.stringify(value))
  const freeze = object => { if (object && typeof object === 'object') { Object.values(object).forEach(freeze); Object.freeze(object) }; return object }
  return freeze(copy)
}
function cancelCapture() { ++captureVersion; analyzeController?.abort(); captureBusy.value = false }
function applyStatus(value) {
  if (status.value?.run?.id && (value.run?.id !== status.value.run.id || value.run?.state !== 'running')) cancelCapture()
  status.value = value
  if (!running.value) stopError.value = ''
  if (!stopBusy.value) void processCapture()
}
async function refresh(schedule = true) {
  const id = props.accountId
  if (!id || stopped) return
  const current = generation, version = ++readVersion
  readController?.abort(); readController = new AbortController()
  try {
    const value = await api.status(id, readController.signal)
    if (current === generation && version === readVersion) { applyStatus(value); if (!startRetry.value) error.value = '' }
  } catch (problem) {
    if (current === generation && version === readVersion && problem.name !== 'AbortError') error.value = problem.message || 'Could not read the simulated bot status.'
  } finally {
    if (schedule && current === generation && !stopped) { clearTimeout(timer); timer = setTimeout(() => refresh(), 1000) }
  }
}
async function start() {
  if (startBusy.value || running.value || !props.accountId) return
  const current = generation
  const request = startRetry.value ?? { request_id: crypto.randomUUID(), account_id: props.accountId, symbol: 'AAPL',
    timeframe: props.timeframe, short_period: props.smaPeriods.short, long_period: props.smaPeriods.long,
    buy_quantity: buyQuantity.value, sell_quantity: sellQuantity.value, sell_all: sellAll.value }
  if (!validBotSettings(request)) { error.value = 'Use valid SMA periods and whole-share quantities from 1 to 1,000,000.'; return }
  const command = ++controlVersion
  startRetry.value = request; startBusy.value = true; error.value = ''; startController = new AbortController()
  ++readVersion
  try {
    const value = await api.start(request, startController.signal)
    if (current === generation && command === controlVersion) { ++readVersion; startRetry.value = null; stopRequested.value = false; applyStatus(value) }
  } catch (problem) {
    if (current === generation && command === controlVersion && problem.name !== 'AbortError') error.value = `${problem.message} Retry uses the same Start request ID.`
  } finally { if (current === generation) { startBusy.value = false; void refresh() } }
}
async function stop() {
  const activeRun = run.value
  if (!activeRun || !running.value || stopBusy.value) return
  const current = generation
  ++controlVersion; startController?.abort()
  stopRequested.value = true; cancelCapture(); stopBusy.value = true; stopError.value = ''; stopController = new AbortController()
  ++readVersion
  try {
    const value = await api.stop(activeRun.id, props.accountId, stopController.signal)
    if (current === generation) { ++readVersion; startRetry.value = null; applyStatus(value) }
  } catch (problem) {
    if (current === generation && problem.name !== 'AbortError') stopError.value = `${problem.message} Stop status is uncertain; retry Stop.`
  } finally { if (current === generation) { stopBusy.value = false; void refresh() } }
}
async function processCapture() {
  const pending = status.value?.pending_step
  if (!running.value || stopRequested.value || stopBusy.value || captureBusy.value || !pending || processed.has(pending.step_id)) return
  const current = generation, active = ++captureVersion, runId = run.value.id
  processed.add(pending.step_id)
  captureBusy.value = true; captureError.value = ''; capturedPng.value = ''
  frozen.value = immutable(pending.snapshot)
  analyzeController = new AbortController()
  const signal = analyzeController.signal
  const valid = () => current === generation && active === captureVersion && running.value && run.value.id === runId && !stopRequested.value && !stopBusy.value && !signal.aborted
  let captured = false
  try {
    await nextTick()
    if (!valid()) return
    const png = await chart.value.captureSnapshot(frozen.value)
    if (!valid()) return
    capturedPng.value = png; captured = true
    await api.analyze(pending.step_id, png, signal)
  } catch (problem) {
    if (valid() && problem.name !== 'AbortError') {
      captureError.value = captured ? `${problem.message} The recorded candle state will be refreshed; this browser will not repeat its model request.`
        : 'Frozen chart capture failed. This candle will be skipped without an order.'
      if (!captured) await api.captureFailure(pending.step_id, 'capture_unavailable', signal).catch(() => {})
    }
  } finally {
    if (current === generation && active === captureVersion) { captureBusy.value = false; void refresh(false) }
  }
}
watch(() => props.accountId, () => {
  ++generation; ++readVersion; ++controlVersion; cancelCapture(); clearTimeout(timer)
  readController?.abort(); startController?.abort(); stopController?.abort()
  status.value = null; frozen.value = null; capturedPng.value = ''; processed.clear(); startRetry.value = null
  startBusy.value = false; stopBusy.value = false; stopRequested.value = false; error.value = ''; stopError.value = ''; captureError.value = ''
  void refresh()
}, { immediate: true })
onBeforeUnmount(() => { stopped = true; ++generation; ++readVersion; cancelCapture(); clearTimeout(timer)
  readController?.abort(); startController?.abort(); stopController?.abort() })
</script>

<template>
  <section class="panel bot-panel" aria-labelledby="bot-title">
    <div class="panel-heading"><div><h2 id="bot-title">Automated paper trading</h2><p>AAPL · SMA + analyst + independent review · simulated only</p></div><strong class="bot-status" data-testid="bot-status">{{ running ? 'Running' : run ? 'Stopped' : accountId ? 'Not started' : 'No paper account selected' }}</strong></div>
    <div class="bot-content">
      <p class="bot-boundary">All trades are simulated. Model agreement cannot bypass Python checks. Orders wait for a later eligible observation; Stop blocks new work and pending bot fills.</p>
      <form class="bot-controls" aria-label="Simulated bot settings" novalidate @submit.prevent="start">
        <label>Buy shares<input v-model.number="buyQuantity" type="number" min="1" max="1000000" step="1" :disabled="running || startBusy || !!startRetry" /></label>
        <label>Sell shares<input v-model.number="sellQuantity" type="number" min="1" max="1000000" step="1" :disabled="running || startBusy || !!startRetry || sellAll" /></label>
        <label class="bot-checkbox"><input v-model="sellAll" type="checkbox" :disabled="running || startBusy || !!startRetry" />Sell entire position</label>
        <button type="submit" :disabled="!accountId || running || startBusy || stopBusy">{{ startBusy ? 'Starting…' : startRetry ? 'Retry Start request' : 'Start simulated bot' }}</button>
        <button type="button" :disabled="!running || stopBusy" @click="stop">{{ stopBusy ? 'Stopping…' : 'Stop simulated bot' }}</button>
      </form>
      <p class="bot-note">New runs use the selected {{ timeframe }} timeframe and SMA {{ smaPeriods.short }}/{{ smaPeriods.long }}. HOLD, disagreement, invalid evidence or unavailable analysis skips the candle.</p>
      <p v-if="settingsChanged" class="bot-note">The active run remains at {{ run.config.timeframe }}, SMA {{ run.config.short_period }}/{{ run.config.long_period }}. Stop before starting with the new dashboard settings.</p>
      <p v-if="run" class="bot-note">Run {{ run.id }} · {{ run.reason || (running ? 'Waiting for a newly completed eligible candle and its frozen chart.' : 'Automatic restart is disabled.') }}</p>
      <p v-if="!accountId" class="bot-note">Enable a separate paper replay account before starting replay automation.</p>
      <p v-if="error" class="bot-error" role="alert">{{ error }}</p><p v-if="stopError" class="bot-error" role="alert">{{ stopError }}</p><p v-if="captureError" class="bot-error" role="alert">{{ captureError }}</p>
      <p v-if="captureBusy" role="status">Capturing and checking the frozen candle. Stop remains available.</p>
      <dl v-if="account" class="bot-balances"><div><dt>Simulated cash</dt><dd data-testid="bot-cash">{{ money(account.cash_micros) }}</dd></div><div><dt>AAPL shares</dt><dd data-testid="bot-shares">{{ account.shares }}</dd></div><div><dt>Realized P&amp;L</dt><dd data-testid="bot-realized">{{ money(account.pnl.current.realized_micros) }}</dd></div><div><dt>Unrealized P&amp;L</dt><dd data-testid="bot-unrealized">{{ money(account.pnl.current.unrealized_micros) }}</dd></div></dl>
      <section v-if="latestStep" class="bot-trace" aria-label="Latest automated decision"><h3>Latest candle outcome · {{ latestStep.state }}</h3><p>{{ latestStep.candle_timestamp }} · {{ latestStep.action || 'No proposed action' }} · {{ latestStep.reason || 'Checking frozen evidence' }}</p><p v-if="latestStep.decision"><b>Analyst interpretation:</b> {{ latestStep.decision.provider_explanation || latestStep.decision.explanation }}</p><p v-if="latestStep.review"><b>Review:</b> {{ latestStep.review.reviewer?.response?.verdict || latestStep.review.status }} · {{ latestStep.review.reviewer?.explanation }}</p><p v-if="latestStep.review?.python_validation"><b>Python validation:</b> {{ latestStep.review.python_validation.valid ? 'passed' : 'rejected' }} {{ latestStep.review.python_validation.errors.join('; ') }}</p><dl class="bot-identities"><div><dt>Decision ID</dt><dd>{{ latestStep.decision_id || 'Not created' }}</dd></div><div><dt>Review ID</dt><dd>{{ latestStep.review_id || 'Not created' }}</dd></div><div><dt>Simulated order</dt><dd>{{ latestStep.order_id ? `#${latestStep.order_id}` : 'No order' }}</dd></div></dl></section>
      <details v-if="frozen" open class="bot-frozen"><summary>Frozen chart used for automation · {{ frozen.candle.timestamp }}</summary><p>{{ frozen.symbol }} / {{ frozen.timeframe }} · cutoff {{ frozen.as_of }} · {{ frozen.snapshot_id }}</p><div class="bot-chart-wrap"><MarketChart ref="chart" mode="snapshot" :observations="observations" :sma="sma" :timeframe="frozen.timeframe" /></div><img v-if="capturedPng" data-testid="bot-capture-preview" :src="capturedPng" alt="PNG submitted for this frozen automated candle" /></details>
    </div>
    <div class="table-scroll"><table><caption>Bot candle audit</caption><thead><tr><th>Candle · UTC</th><th>Action</th><th>State</th><th>Order</th><th>Reason</th></tr></thead><tbody><tr v-for="step in steps" :key="step.id"><td>{{ step.candle_timestamp }}</td><td>{{ step.action || '—' }}</td><td data-testid="bot-step-state">{{ step.state }}</td><td>{{ step.order_id ? `#${step.order_id}` : '—' }}</td><td>{{ step.reason || '—' }}</td></tr><tr v-if="!steps.length"><td colspan="5">No automated candle evaluations yet.</td></tr></tbody></table></div>
    <div v-if="account" class="table-scroll"><table><caption>Simulated account order history</caption><thead><tr><th>Order</th><th>Action</th><th>Shares</th><th>Status</th><th>Fill price</th></tr></thead><tbody><tr v-for="order in account.orders" :key="order.id"><td>#{{ order.id }}</td><td>{{ order.side }}</td><td>{{ order.quantity }}</td><td>{{ order.status }}</td><td>{{ order.price_micros == null ? '—' : money(order.price_micros) }}</td></tr><tr v-if="!account.orders.length"><td colspan="5">No simulated orders.</td></tr></tbody></table></div>
  </section>
</template>

<style scoped>
.bot-panel { margin-top: 22px; }.bot-content { padding: 0 22px 22px; }.bot-status { color:#83c9fc; font-size:13px; }.bot-boundary,.bot-note { color:#9eafc2; line-height:1.6; }.bot-note { font-size:12px; overflow-wrap:anywhere; }.bot-controls { display:flex; align-items:end; flex-wrap:wrap; gap:12px; margin:18px 0; }label { display:flex; flex-direction:column; gap:7px; font-size:12px; color:#b6c6d7; }input[type=number] { width:120px; padding:9px; border:1px solid #36516a; background:#101720; color:#e3edf7; border-radius:5px; } .bot-checkbox { flex-direction:row; align-items:center; padding-bottom:10px; }button { padding:10px 12px; border:1px solid #385d78; border-radius:5px; background:#193347; color:#d8ebfa; font:inherit; font-size:12px; cursor:pointer; }button:disabled,input:disabled { opacity:.45; cursor:default; }.bot-error { color:#f4a0a8; line-height:1.6; }.bot-balances,.bot-identities { display:grid; grid-template-columns:repeat(auto-fit,minmax(170px,1fr)); gap:18px; margin:22px 0; }dt { font-size:11px; color:#91a7bc; text-transform:uppercase; }dd { margin:7px 0 0; color:#dce8f5; overflow-wrap:anywhere; }.bot-balances dd { font-size:21px; }.bot-trace { padding:16px; background:#101b26; border:1px solid #2c4359; border-radius:6px; }.bot-trace h3 { margin-top:0; font-size:15px; }.bot-trace p { color:#b7c7d9; font-size:13px; line-height:1.6; overflow-wrap:anywhere; }.bot-frozen { margin-top:18px; }.bot-frozen summary { cursor:pointer; color:#9bc6e5; font-size:13px; }.bot-frozen p { font-size:11px; color:#91a7bc; overflow-wrap:anywhere; }.bot-chart-wrap { height:330px; margin-top:14px; }.bot-chart-wrap :deep(.chart-canvas) { width:100%; height:100%; }.bot-frozen img { display:block; max-width:100%; margin-top:14px; }td { font-size:12px; }@media(max-width:650px) { .bot-content { padding:0 14px 16px; }.bot-controls { align-items:stretch; flex-direction:column; }.bot-controls input[type=number] { width:100%; box-sizing:border-box; }.bot-controls button { width:100%; }.bot-chart-wrap { height:300px; } }
</style>

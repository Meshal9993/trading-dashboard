<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import MarketChart from './MarketChart.vue'
import DecisionReview from './DecisionReview.vue'
import LiveVoice from './LiveVoice.vue'
import { createAiClient, validateReviewableAnalyst } from '../services/aiClient'

const props = defineProps({
  accountId: { type: String, default: 'live' },
  timeframe: { type: String, default: '1m' },
  smaPeriods: { type: Object, default: () => ({ short: 3, long: 5 }) },
})
const api = createAiClient()
const snapshot = shallowRef(null)
const decision = shallowRef(null)
const vision = shallowRef(null)
const messages = ref([])
const snapshotId = ref('')
const decisionId = ref('')
const question = ref('')
const capture = ref('')
const error = ref('')
const failure = shallowRef(null)
const pending = ref('')
const chart = ref(null)
let generation = 0
let controller
const frozenObservations = computed(() => (snapshot.value?.candles ?? []).map(candle => ({
  ...candle, event_time: candle.timestamp, observation_id: candle.timestamp, revision: 0, is_complete: true,
})))
const frozenSma = computed(() => snapshot.value ? {
  short_period: snapshot.value.sma.short_period, long_period: snapshot.value.sma.long_period,
  points: snapshot.value.sma_points,
} : null)
const currentSettings = computed(() => snapshot.value && (snapshot.value.account_id !== props.accountId ||
  snapshot.value.timeframe !== props.timeframe || snapshot.value.sma.short_period !== props.smaPeriods.short ||
  snapshot.value.sma.long_period !== props.smaPeriods.long))
const facts = value => Object.entries(value ?? {}).map(([key, item]) => [key.replaceAll('_', ' '), typeof item === 'object' ? JSON.stringify(item) : String(item)])
const money = micros => micros == null ? 'Unavailable' : new Intl.NumberFormat('en-US', { style: 'currency', currency: 'USD' }).format(micros / 1_000_000)

function cancel() { generation++; controller?.abort(); pending.value = '' }
function clearAnalysis() { decision.value = null; vision.value = null; messages.value = []; capture.value = ''; failure.value = null }
function frozenCopy(value) {
  const clone = JSON.parse(JSON.stringify(value))
  const freeze = item => {
    if (item && typeof item === 'object') { Object.values(item).forEach(freeze); Object.freeze(item) }
    return item
  }
  return freeze(clone)
}
function selectSnapshot(value) {
  snapshot.value = frozenCopy(value)
  snapshotId.value = value.snapshot_id
  clearAnalysis()
}
async function run(label, work) {
  cancel()
  const active = generation
  controller = new AbortController()
  pending.value = label
  error.value = ''
  failure.value = null
  const valid = () => active === generation && !controller.signal.aborted
  try { await work(controller.signal, valid) } catch (problem) {
    if (valid() && problem.name !== 'AbortError') {
      error.value = problem.message || 'AI analysis is unavailable.'
      failure.value = problem.record ?? null
    }
  } finally { if (active === generation) pending.value = '' }
}
async function freeze() {
  if (!props.accountId) { error.value = 'Start a paper replay account before freezing replay context, or load a saved snapshot.'; return }
  await run('Freezing completed-candle context…', async (signal, valid) => {
    const value = await api.createSnapshot({ symbol: 'AAPL', account_id: props.accountId, timeframe: props.timeframe,
      short_period: props.smaPeriods.short, long_period: props.smaPeriods.long, order_quantity: 1 }, signal)
    if (valid()) selectSnapshot(value)
  })
}
async function loadSnapshot() {
  const id = snapshotId.value.trim()
  await run('Loading saved snapshot…', async (signal, valid) => {
    const value = await api.getSnapshot(id, signal)
    if (valid()) selectSnapshot(value)
  })
}
async function loadDecision() {
  const id = decisionId.value.trim()
  await run('Loading saved decision…', async (signal, valid) => {
    const result = await api.getDecision(id, signal)
    if (!valid()) return
    const value = await api.getSnapshot(result.snapshot_id, signal)
    if (valid()) { selectSnapshot(value); decision.value = result }
  })
}
async function requestDecision() {
  const frozen = snapshot.value
  if (!frozen) return
  await run('Requesting read-only decision…', async (signal, valid) => {
    try {
      const result = await api.decide(frozen.snapshot_id, signal)
      if (valid()) decision.value = result
    } catch (problem) {
      if (valid() && problem.record?.status === 'invalid_decision') {
        try { decision.value = validateReviewableAnalyst(problem.record, frozen.snapshot_id) } catch { /* Keep malformed failures out of review. */ }
      }
      throw problem
    }
  })
}
async function askChart() {
  const frozen = snapshot.value
  if (!frozen) return
  capture.value = ''
  vision.value = null
  await run('Capturing and analyzing frozen chart…', async (signal, valid) => {
    const png = await chart.value.captureSnapshot(frozen)
    if (!valid()) return
    capture.value = png
    const result = await api.vision(frozen.snapshot_id, png, signal)
    if (valid()) vision.value = result
  })
}
async function askChat() {
  const frozen = snapshot.value
  const text = question.value.trim()
  if (!frozen || !text) return
  const context = { ...(decision.value ? { decision_id: decision.value.decision_id } : {}),
    ...(vision.value ? { vision_id: vision.value.analysis_id } : {}) }
  await run('Checking saved evidence…', async (signal, valid) => {
    const result = await api.chat(frozen.snapshot_id, text, context, signal)
    if (valid()) { messages.value.push({ ...result, question: text }); question.value = '' }
  })
}
watch(() => [props.accountId, props.timeframe, props.smaPeriods.short, props.smaPeriods.long], cancel)
onBeforeUnmount(cancel)
</script>

<template>
  <section class="panel decision-workspace" aria-labelledby="decision-workspace-title">
    <div class="panel-heading"><div><h2 id="decision-workspace-title">AI evidence workspace</h2><p>Frozen context · analysis only · simulated account</p></div><span class="read-only-tag">READ ONLY</span></div>
    <div class="ai-content">
      <p class="ai-boundary">Text and vision use deterministic offline mocks by default. Model interpretations are separate from verified Python facts. Analysis and chat cannot place trades.</p>
      <div class="ai-controls">
        <button type="button" :disabled="!!pending || !accountId" @click="freeze">Freeze latest completed snapshot</button>
        <form aria-label="Load saved snapshot" @submit.prevent="loadSnapshot"><label>Saved snapshot ID<input v-model="snapshotId" autocomplete="off" placeholder="ds_…" /></label><button :disabled="!!pending || !snapshotId.trim()">Load snapshot</button></form>
        <form aria-label="Load saved decision" @submit.prevent="loadDecision"><label>Saved decision ID<input v-model="decisionId" autocomplete="off" placeholder="Decision UUID" /></label><button :disabled="!!pending || !decisionId.trim()">Load decision</button></form>
      </div>
      <p v-if="!accountId" class="ai-note">Replay has no paper account yet. Load a saved snapshot, or enable a separate paper replay account.</p>
      <p v-if="pending" role="status">{{ pending }}</p>
      <div v-if="error" class="ai-error" role="alert"><strong>{{ error }}</strong><span v-if="failure?.status"> · {{ failure.status }}</span><ul v-if="failure?.validation_errors?.length"><li v-for="item in failure.validation_errors" :key="item">{{ item }}</li></ul></div>
      <p v-if="!snapshot" class="ai-empty">Freeze an eligible completed candle or load a saved snapshot to inspect its exact evidence.</p>
      <template v-else>
        <p v-if="currentSettings" class="ai-note">The dashboard settings have changed. This saved snapshot and chart remain frozen at the values below.</p>
        <div class="snapshot-heading"><h3>Selected snapshot · {{ snapshot.symbol }} / {{ snapshot.timeframe }}</h3><code data-testid="snapshot-id">{{ snapshot.snapshot_id }}</code></div>
        <dl class="snapshot-facts" aria-label="Verified snapshot facts">
          <div><dt>Source</dt><dd>{{ snapshot.source }} · recorded context</dd></div><div><dt>Snapshot cutoff · UTC</dt><dd>{{ snapshot.as_of }}</dd></div>
          <div><dt>Completed candle · UTC</dt><dd>{{ snapshot.candle.timestamp }}</dd></div><div><dt>Close</dt><dd>{{ snapshot.candle.close }}</dd></div>
          <div><dt>Short SMA ({{ snapshot.sma.short_period }})</dt><dd>{{ snapshot.sma.short }}</dd></div><div><dt>Long SMA ({{ snapshot.sma.long_period }})</dt><dd>{{ snapshot.sma.long }}</dd></div>
          <div><dt>Python crossover</dt><dd data-testid="snapshot-crossover">{{ snapshot.sma.crossover || 'none' }}</dd></div><div><dt>Receipt prefix</dt><dd>{{ snapshot.arrival_sequence }}</dd></div>
          <div><dt>Simulated account</dt><dd>{{ snapshot.account_id }}</dd></div><div><dt>Simulated cash</dt><dd>{{ money(snapshot.account.cash_micros) }}</dd></div><div><dt>Shares</dt><dd>{{ snapshot.account.shares }}</dd></div>
        </dl>
        <div class="frozen-chart-wrap" data-testid="frozen-chart"><MarketChart ref="chart" mode="snapshot" :observations="frozenObservations" :sma="frozenSma" :timeframe="snapshot.timeframe" /></div>
        <div class="ai-actions"><button :disabled="!!pending" @click="requestDecision">Request decision</button><button :disabled="!!pending" @click="askChart">Ask about chart</button></div>
        <section v-if="decision" class="ai-result" aria-label="Saved decision"><h3>Decision · {{ decision.status }}</h3><p><b>{{ decision.action || 'No valid action' }}</b> · {{ decision.provider }} / {{ decision.model }}</p><p class="ai-facts"><b>Backend facts and validation:</b> {{ decision.explanation }}</p><p v-if="decision.provider_explanation"><b>Model interpretation:</b> {{ decision.provider_explanation }}</p><code>{{ decision.decision_id }}</code><p>No order or execution authorization was created.</p></section>
        <DecisionReview v-if="decision" :decision="decision" :snapshot="snapshot" :vision="vision" />
        <LiveVoice :key="`${snapshot.snapshot_id}:${decision?.decision_id || ''}`" :snapshot-id="snapshot.snapshot_id" :decision-id="decision?.decision_id || null" :cutoff="snapshot.as_of" />
        <figure v-if="capture" class="capture-preview"><img data-testid="chart-capture-preview" :src="capture" :alt="`Frozen ${snapshot.symbol} ${snapshot.timeframe} chart through ${snapshot.as_of}`" /><figcaption>Submitted PNG · {{ snapshot.symbol }} / {{ snapshot.timeframe }} · cutoff {{ snapshot.as_of }} · {{ snapshot.snapshot_id }}</figcaption></figure>
        <section v-if="vision" class="ai-result" aria-label="Chart analysis"><h3 data-testid="vision-status">Chart analysis · {{ vision.status }}</h3><p>Vision provider: {{ vision.provider }} / {{ vision.model }}</p><dl class="snapshot-facts" data-testid="vision-answers"><div v-for="[key, value] in Object.entries(vision.answers || {})" :key="key"><dt>Model {{ key }}</dt><dd>{{ value }}</dd></div></dl><p><b>Model interpretation:</b> {{ vision.interpretation }}</p><h4>Verified Python facts</h4><dl class="evidence-facts"><div v-for="[key, value] in facts(vision.verified_facts)" :key="key"><dt>{{ key }}</dt><dd>{{ value }}</dd></div></dl><p v-if="vision.validation_errors?.length" class="ai-error">{{ vision.validation_errors.join('; ') }}</p><p>Analysis only · no trade execution.</p></section>
        <section class="ai-chat" aria-labelledby="ai-chat-title"><h3 id="ai-chat-title">Ask about saved evidence</h3><p>Questions use this snapshot's observations, SMA signals, paper orders, P&amp;L and linked decisions. Missing facts remain unavailable.</p>
          <form aria-label="Ask grounded chat" @submit.prevent="askChat"><label>Question<textarea v-model="question" maxlength="1000" rows="2" placeholder="What does the SMA signal show?" /></label><button :disabled="!!pending || !question.trim()">Ask saved context</button></form>
          <ol class="chat-messages" aria-live="polite"><li v-for="message in messages" :key="message.message_id"><p><b>You:</b> {{ message.question }}</p><p class="grounded-answer" data-testid="chat-answer"><b>Verified answer:</b> {{ message.grounded_answer }}</p><p><b>Model interpretation:</b> {{ message.interpretation }}</p><p class="ai-note">{{ message.provider }} / {{ message.model }} · {{ message.status }}</p><details><summary>Evidence references and Python facts</summary><p>{{ message.evidence_refs.join(' · ') || 'No supporting evidence available.' }}</p><dl class="evidence-facts"><div v-for="[key, value] in facts(message.verified_facts)" :key="key"><dt>{{ key }}</dt><dd>{{ value }}</dd></div></dl></details></li></ol>
        </section>
      </template>
    </div>
  </section>
</template>

<style scoped>
.decision-workspace { margin-top: 22px; }
.ai-content { padding: 0 22px 22px; }
.ai-boundary,.ai-note,.ai-empty { color: #9cabbc; line-height: 1.55; }
.read-only-tag { color: #83c9fc; border: 1px solid #36566d; padding: 5px 8px; border-radius: 4px; font-size: 10px; letter-spacing: .08em; }
.ai-controls { display: flex; align-items: end; flex-wrap: wrap; gap: 14px; margin: 18px 0; }
.ai-controls form { display: flex; align-items: end; gap: 8px; flex: 1; min-width: 235px; }
label { display: flex; flex-direction: column; gap: 6px; font-size: 12px; color: #b5c1cf; flex: 1; }
input,textarea { width: 100%; box-sizing: border-box; background: #101720; border: 1px solid #344250; border-radius: 5px; color: #e3eaf2; padding: 9px 10px; font: inherit; }
button { padding: 10px 12px; border-radius: 5px; background: #193347; border: 1px solid #385d78; color: #d8ebfa; cursor: pointer; font: inherit; font-size: 12px; }
button:disabled { opacity: .45; cursor: default; }
.ai-error { color: #f4a0a8; line-height: 1.5; margin: 12px 0; }
.snapshot-heading { margin-top: 22px; }
h3 { color: #dce5ef; font-size: 15px; margin: 0 0 8px; }
h4 { font-size: 13px; margin-bottom: 10px; }
code { color: #a5bbcb; font-size: 11px; overflow-wrap: anywhere; }
.snapshot-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr)); gap: 16px; margin: 20px 0; }
dt { font-size: 11px; color: #92a1b3; margin-bottom: 6px; text-transform: uppercase; }
dd { margin: 0; color: #dde5ef; font-size: 13px; overflow-wrap: anywhere; }
.frozen-chart-wrap { height: 360px; position: relative; border: 1px solid #25303d; border-radius: 6px; overflow: hidden; }
.frozen-chart-wrap :deep(.chart-canvas) { height: 100%; width: 100%; }
.ai-actions { display: flex; flex-wrap: wrap; gap: 10px; margin: 16px 0; }
.ai-result,.ai-chat { padding: 18px; background: #101720; border: 1px solid #253442; border-radius: 6px; margin-top: 18px; }
.ai-result p,.ai-chat p { font-size: 13px; line-height: 1.65; color: #b6c3d1; overflow-wrap: anywhere; }
.ai-facts,.grounded-answer { border-left: 2px solid #2ec4a0; padding-left: 12px; }
.capture-preview { margin: 20px 0; }
.capture-preview img { display: block; width: 100%; border: 1px solid #344250; border-radius: 5px; }
figcaption { color: #9cabbc; font-size: 11px; line-height: 1.6; margin-top: 8px; overflow-wrap: anywhere; }
.ai-chat form { display: flex; align-items: end; gap: 10px; }
.chat-messages { list-style: none; padding: 0; margin-bottom: 0; }
.chat-messages li { border-top: 1px solid #2b3745; margin-top: 18px; padding-top: 12px; }
summary { color: #9bc6e5; cursor: pointer; font-size: 12px; }
.evidence-facts > div { margin-top: 12px; }
@media (max-width: 650px) { .ai-content { padding: 0 14px 16px; } .ai-controls { flex-direction: column; align-items: stretch; } .ai-controls > button { width: 100%; } .ai-controls form { flex: initial; } .ai-controls form,.ai-chat form { flex-direction: column; align-items: stretch; min-width: 0; width: 100%; } .frozen-chart-wrap { height: 310px; } }
</style>

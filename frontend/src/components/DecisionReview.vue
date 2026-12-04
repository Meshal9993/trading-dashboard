<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { createAiClient, validateReviewRecord, validateReviewableAnalyst } from '../services/aiClient'

const props = defineProps({ decision: { type: Object, required: true }, snapshot: { type: Object, required: true }, vision: Object })
const api = createAiClient()
const review = shallowRef(null)
const pending = ref('')
const error = ref('')
let generation = 0
let controller
const identitiesMatch = computed(() => props.decision?.snapshot_id === props.snapshot?.snapshot_id)
const reviewable = computed(() => {
  try { validateReviewableAnalyst(props.decision, props.snapshot.snapshot_id); return true } catch { return false }
})
const visionAvailable = computed(() => props.vision?.status === 'valid' && props.vision.snapshot_id === props.snapshot.snapshot_id)
const verdict = computed(() => review.value?.reviewer.response?.verdict || 'No valid reviewer verdict')
function cancel() { generation++; controller?.abort(); pending.value = '' }
function reset() {
  cancel(); review.value = null; error.value = ''
  if (props.decision?.review) {
    try { review.value = validateReviewRecord(props.decision.review, props.decision.decision_id, props.snapshot.snapshot_id) }
    catch (problem) { error.value = problem.message }
  }
}
async function request(savedOnly) {
  if (!identitiesMatch.value) { error.value = 'The selected analyst decision belongs to a different frozen snapshot.'; return }
  cancel()
  const active = generation
  const decisionId = props.decision.decision_id
  const contextId = props.snapshot.snapshot_id
  controller = new AbortController()
  const signal = controller.signal
  pending.value = savedOnly ? 'Loading recorded review…' : 'Independent reviewer checking frozen evidence…'
  error.value = ''
  const current = () => active === generation && !signal.aborted
  try {
    const value = savedOnly ? await api.getReviewForDecision(decisionId, contextId, signal)
      : await api.review(decisionId, contextId, visionAvailable.value ? props.vision.analysis_id : null, signal)
    if (current()) review.value = value
  } catch (problem) {
    if (current() && problem.name !== 'AbortError') {
      error.value = problem.message || 'Reviewer service is unavailable.'
      if (problem.record?.review_id && problem.record?.completed_at) {
        try { review.value = validateReviewRecord(problem.record, decisionId, contextId) }
        catch { error.value = 'The returned review does not match the selected frozen evidence.' }
      }
    }
  } finally { if (current()) pending.value = '' }
}
watch(() => [props.decision.decision_id, props.snapshot.snapshot_id, props.vision?.analysis_id], reset, { immediate: true })
onBeforeUnmount(cancel)
</script>

<template>
  <section class="decision-review" aria-labelledby="decision-review-title">
    <div class="review-heading"><h3 id="decision-review-title">Independent agent review</h3><span>READ ONLY</span></div>
    <p>Review checks the saved analyst proposal against the same frozen snapshot. Python validation has final authority. No review can place an order.</p>
    <dl class="review-facts"><div><dt>Analyst proposal</dt><dd>{{ decision.action || 'No valid action' }} · {{ decision.quantity ?? 'Unknown' }} shares</dd></div><div><dt>Analyst provider / model</dt><dd>{{ decision.provider }} / {{ decision.model }}</dd></div><div><dt>Analyst status</dt><dd>{{ decision.status }}</dd></div><div><dt>Snapshot cutoff · UTC</dt><dd>{{ snapshot.as_of }}</dd></div></dl>
    <p><b>Saved analyst explanation:</b> {{ decision.provider_explanation || decision.explanation }}</p>
    <p v-if="visionAvailable" class="review-note">The matching chart PNG and named vision answers will accompany the frozen evidence.</p>
    <p v-else-if="vision" class="review-note">This chart analysis is not valid matching evidence and will not be attached.</p>
    <p v-if="!reviewable" class="review-note">This record has no supported, well-formed proposal to submit to a reviewer.</p>
    <div class="review-controls"><button type="button" :disabled="!!pending || !identitiesMatch || !reviewable" @click="request(false)">Review decision</button><button type="button" :disabled="!!pending || !identitiesMatch" @click="request(true)">Reload saved review</button></div>
    <p class="review-note">Retries return the canonical recorded review without another model call. Use a new analyst decision for a new review attempt.</p>
    <p v-if="pending" role="status">{{ pending }}</p>
    <p v-if="error" class="review-error" role="alert">{{ error }}</p>
    <p v-if="!review && !pending" class="review-note">No review loaded for this decision.</p>
    <div v-if="review" class="review-result">
      <h4 data-testid="review-status">Review · {{ review.final_status }} <span v-if="review.status !== review.final_status">/ {{ review.status }}</span></h4>
      <code data-testid="review-id">{{ review.review_id }}</code>
      <dl class="review-facts"><div><dt>Reviewer provider / model</dt><dd>{{ review.reviewer.provider }} / {{ review.reviewer.model }}</dd></div><div><dt>Reviewer verdict</dt><dd data-testid="review-verdict">{{ verdict }}</dd></div><div><dt>Review started · UTC</dt><dd>{{ review.created_at }}</dd></div><div><dt>Review completed · UTC</dt><dd>{{ review.completed_at }}</dd></div></dl>
      <p><b>Reviewer interpretation:</b> {{ review.reviewer.response?.explanation || review.reviewer.explanation }}</p>
      <div class="python-result" data-testid="review-python"><b>Python validation: {{ review.python_validation.valid ? 'passed' : 'rejected' }}</b><ul v-if="review.python_validation.errors.length"><li v-for="item in review.python_validation.errors" :key="item">{{ item }}</li></ul><p>Checked {{ review.python_validation.checked_at }}</p></div>
      <p class="review-boundary">Recorded review outcome only. An approval is not current execution authorization. Stage 3 never creates orders or changes cash, positions or P&amp;L.</p>
    </div>
  </section>
</template>

<style scoped>
.decision-review { margin-top: 18px; padding: 18px; border: 1px solid #36546b; border-radius: 6px; background: #101b26; }
.review-heading { display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: 12px; }
h3 { color: #dce5ef; font-size: 15px; margin: 0; } h4 { color: #dce5ef; font-size: 14px; margin-bottom: 12px; }
.review-heading span { font-size: 10px; color: #83c9fc; letter-spacing: .08em; }
p,li { color: #b7c6d6; font-size: 13px; line-height: 1.65; overflow-wrap: anywhere; }
.review-facts { display: grid; grid-template-columns: repeat(auto-fit, minmax(175px, 1fr)); gap: 14px; margin: 18px 0; }
dt { color: #92a7bb; font-size: 11px; text-transform: uppercase; margin-bottom: 6px; } dd { margin: 0; color: #dce5ef; font-size: 13px; overflow-wrap: anywhere; }
.review-controls { display: flex; flex-wrap: wrap; gap: 10px; }
button { padding: 10px 12px; color: #d8ebfa; background: #193347; border: 1px solid #385d78; border-radius: 5px; font: inherit; font-size: 12px; cursor: pointer; }
button:disabled { opacity: .45; cursor: default; }
.review-note { color: #95a9bd; font-size: 12px; }.review-error { color: #f4a0a8; }
.python-result { border-left: 2px solid #83c9fc; padding-left: 12px; color: #d1e5f5; margin-top: 18px; }
.review-boundary { border-top: 1px solid #2b4258; padding-top: 12px; }
code { color: #a7bfd2; font-size: 11px; overflow-wrap: anywhere; }
@media (max-width:650px) { .decision-review { padding: 14px; }.review-controls { flex-direction: column; }.review-controls button { width: 100%; }.review-facts { grid-template-columns: 1fr; } }
</style>

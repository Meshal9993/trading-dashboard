<script setup>
import { computed, onBeforeUnmount, ref, shallowRef, watch } from 'vue'
import { createVoiceConnection } from '../services/voiceConnection'

const props = defineProps({
  snapshotId: { type: String, required: true },
  decisionId: { type: String, default: null },
  cutoff: { type: String, default: '' },
})
const voice = createVoiceConnection({ onChange: value => { state.value = value } })
const state = shallowRef(voice.getState())
const question = ref('')
const busy = computed(() => ['starting', 'connected', 'stopping'].includes(state.value.status))
const matching = computed(() => state.value.session?.context.snapshot_id === props.snapshotId &&
  state.value.session?.context.decision_id === props.decisionId)
const facts = computed(() => matching.value ? Object.entries(state.value.session.context.verified_facts).map(([key, value]) =>
  [key.replaceAll('_', ' '), typeof value === 'object' ? JSON.stringify(value) : String(value)]) : [])
const modeLabel = computed(() => state.value.config?.provider === 'disabled' ||
  (state.value.config?.provider === 'openai' && !state.value.config.live_enabled) ? 'Live voice disabled · no provider connection' :
  state.value.mode === 'webrtc' ? 'Live voice · provider audio' : 'Mock voice · no audio or provider connection')
async function ask() {
  const text = question.value.trim()
  if (!text) return
  await voice.question(text)
  if (!state.value.error) question.value = ''
}
watch(() => [props.snapshotId, props.decisionId], () => { question.value = ''; void voice.stop('context_changed') })
onBeforeUnmount(() => { void voice.stop() })
</script>

<template>
  <section class="live-voice" aria-labelledby="voice-title">
    <div class="voice-heading"><h3 id="voice-title">Voice about saved evidence</h3><span>READ ONLY</span></div>
    <p class="voice-mode" data-testid="voice-mode">{{ modeLabel }}</p>
    <p>Voice uses this frozen snapshot. AI speech is interpretation, separate from verified Python facts. Voice cannot place trades, approve execution or change the simulated account.</p>
    <div data-testid="voice-context" class="voice-context"><p>Saved snapshot: <code>{{ snapshotId }}</code></p><p v-if="decisionId">Saved decision: <code>{{ decisionId }}</code></p><p>Saved cutoff · UTC: {{ cutoff || 'See selected snapshot' }}</p></div>
    <p v-if="!state.config">Default mode is the offline mock. Start checks the server configuration. Only enabled provider audio requests microphone permission.</p>
    <p role="status" data-testid="voice-status">Voice · {{ state.status }}</p>
    <p v-if="state.error" role="alert" data-testid="voice-error">{{ state.error }}</p>
    <div class="voice-controls">
      <button type="button" :disabled="busy" @click="voice.start(snapshotId, decisionId)">Start voice session</button>
      <button type="button" :disabled="!busy || state.status === 'stopping'" @click="voice.stop()">Stop voice session</button>
      <template v-if="state.mode === 'webrtc' && state.status === 'connected'">
        <button type="button" @click="voice.toggleMicrophone()">{{ state.microphoneEnabled ? 'Mute microphone' : 'Unmute microphone' }}</button>
        <button type="button" @click="voice.toggleSpeaker()">{{ state.speakerMuted ? 'Unmute audio' : 'Mute audio' }}</button>
      </template>
      <button v-if="state.autoplayBlocked" type="button" @click="voice.resumeAudio()">Play voice audio</button>
    </div>
    <p data-testid="voice-microphone">Microphone: {{ state.microphoneEnabled ? 'active' : 'off' }}</p>
    <p v-if="state.autoplayBlocked" class="voice-note">Audio playback was blocked by your browser. Use Play voice audio to hear the session.</p>
    <template v-if="matching">
      <p>Session: <code data-testid="voice-session-id">{{ state.session.session_id }}</code> · expires {{ state.session.expires_at }} · maximum {{ state.config.max_session_seconds }} seconds</p>
      <details><summary>Verified Python facts from frozen context</summary><dl><div v-for="[key, value] in facts" :key="key"><dt>{{ key }}</dt><dd>{{ value }}</dd></div></dl></details>
      <form v-if="state.mode === 'mock' && state.status === 'connected'" aria-label="Ask voice saved context" @submit.prevent="ask"><label>Mock saved-context question<textarea v-model="question" aria-label="Voice question" maxlength="1000" rows="2" placeholder="Explain this saved SMA crossover" /></label><button :disabled="state.questionPending || !question.trim()">Ask saved-context question</button></form>
      <ol v-if="state.mode === 'mock'" class="voice-answers" aria-live="polite"><li v-for="(answer, index) in state.messages" :key="index"><p>You: {{ answer.question }}</p><p data-testid="voice-answer"><b>Grounded mock answer:</b> {{ answer.grounded_answer }}</p><p>Saved evidence: {{ answer.evidence_refs.join(' · ') || 'Unavailable' }}</p></li></ol>
      <div v-if="state.mode === 'webrtc'" data-testid="voice-transcript" class="voice-transcript" aria-live="polite"><p><b>Input transcript:</b> {{ state.inputTranscript || 'No transcript received.' }}</p><p><b>AI speech · interpretation:</b> {{ state.outputTranscript || 'No transcript received.' }}</p></div>
    </template>
    <p v-if="state.finalization === 'confirmed'" class="voice-note">Provider session closure acknowledged. Microphone and local connection released.</p>
    <p v-else-if="state.finalization === 'unconfirmed'" class="voice-note">Microphone and local connection released. Provider finalization was not confirmed; backend Stop records local closure only.</p>
  </section>
</template>

<style scoped>
.live-voice { padding: 18px; background: #101720; border: 1px solid #29445a; border-radius: 6px; margin-top: 18px; color: #b6c3d1; font-size: 13px; line-height: 1.6; }
.voice-heading { display: flex; align-items: center; justify-content: space-between; gap: 12px; }
h3 { margin: 0; font-size: 15px; color: #dce5ef; }
.voice-heading span { color: #83c9fc; font-size: 10px; letter-spacing: .08em; }
.voice-mode { color: #9fd3ef; }
.voice-context { border-left: 2px solid #36566d; padding-left: 12px; overflow-wrap: anywhere; }
.voice-context p { margin: 4px 0; }
.voice-controls { display: flex; flex-wrap: wrap; gap: 10px; }
button { padding: 9px 12px; border: 1px solid #385d78; border-radius: 5px; background: #193347; color: #d8ebfa; cursor: pointer; font: inherit; font-size: 12px; }
button:disabled { opacity: .45; cursor: default; }
[role=alert] { color: #f4a0a8; }
.voice-note,code { color: #9cabbc; font-size: 12px; overflow-wrap: anywhere; }
summary { color: #9bc6e5; cursor: pointer; }
dl > div { margin-top: 10px; } dt { color: #93a7b8; text-transform: uppercase; font-size: 11px; } dd { margin: 0; overflow-wrap: anywhere; }
form { display: flex; gap: 10px; align-items: end; margin-top: 18px; }
label { display: flex; flex: 1; flex-direction: column; gap: 6px; }
textarea { box-sizing: border-box; width: 100%; border: 1px solid #344250; border-radius: 5px; padding: 9px; color: #e3eaf2; background: #0c131c; font: inherit; }
.voice-answers { list-style: none; padding: 0; } .voice-answers li,.voice-transcript { border-top: 1px solid #2b3745; margin-top: 14px; padding-top: 10px; overflow-wrap: anywhere; }
@media (max-width: 650px) { form { flex-direction: column; align-items: stretch; } }
</style>

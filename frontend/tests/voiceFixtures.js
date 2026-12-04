export const voiceSnapshot = 'ds_' + 'a'.repeat(64)
export const voiceDecision = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7091'
export const voiceRequest = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7092'
export const voiceConfig = (live = false) => ({ provider: live ? 'openai' : 'mock', live_enabled: live,
  model: live ? 'gpt-live-1.1' : 'offline-voice-v1', supported_model: 'gpt-live-1.1', max_session_seconds: 300, read_only: true, execution_eligible: false })
export const voicePayload = (sdp = null) => ({ request_id: voiceRequest, snapshot_id: voiceSnapshot, decision_id: null, sdp })
export function voiceSession(request = voicePayload(), timestamp = Date.now()) {
  const live = request.sdp !== null
  return { session_id: request.request_id, provider: live ? 'openai' : 'mock', mode: live ? 'webrtc' : 'mock',
    model: live ? 'gpt-live-1.1' : 'offline-voice-v1', created_at: new Date(timestamp).toISOString(), expires_at: new Date(timestamp + 300_000).toISOString(),
    read_only: true, execution_eligible: false,
    context: { snapshot_id: request.snapshot_id, decision_id: request.decision_id,
      verified_facts: { symbol: 'AAPL', as_of: '2026-11-09T15:05:10Z', crossover: 'up' } },
    session: { id: live ? 'opaque-provider-session' : null }, transport: { type: live ? 'webrtc' : 'mock', sdp: live ? 'answer-sdp' : null } }
}
export const voiceAnswer = () => ({ grounded_answer: 'The saved crossover is up.', evidence_refs: ['sma.crossover'],
  provider: 'mock', read_only: true, execution_eligible: false })
export const voiceStopped = () => ({ session_id: voiceRequest, status: 'stopped', read_only: true, execution_eligible: false })

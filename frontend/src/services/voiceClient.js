// Same-origin, read-only voice transport. No order or bot execution endpoint exists here.
export class VoiceError extends Error {
  constructor(code = 'unavailable') {
    const messages = {
      unavailable: 'Voice is unavailable. Try starting a new session.',
      disabled: 'Live voice is disabled. No microphone or provider connection was opened.',
      invalid_context: 'Select a valid saved snapshot and matching decision for voice.',
      invalid_response: 'Voice returned an unsupported or mismatched response.',
      permission_denied: 'Microphone permission was denied. Allow access and start a new session.',
      unsupported: 'This browser does not support microphone voice sessions.',
      timeout: 'Voice setup timed out. The microphone has been released.',
      network: 'The voice connection was interrupted. Start a new session to reconnect.',
      expired: 'The voice session expired. Start a new session to continue.',
      invalid_event: 'The voice connection sent an unsupported event and was closed.',
    }
    super(messages[code] || messages.unavailable)
    this.name = 'VoiceError'
    this.code = code
  }
}

export const voiceSnapshotId = value => typeof value === 'string' && /^ds_[a-f0-9]{64}$/.test(value)
export const voiceUuid = value => typeof value === 'string' && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(value)
const object = value => value !== null && typeof value === 'object' && !Array.isArray(value)
const readOnly = value => value?.read_only === true && value.execution_eligible === false
const validTime = value => typeof value === 'string' && Number.isFinite(Date.parse(value))
const providerModel = value => value.provider === 'mock' ? value.model === 'offline-voice-v1' : value.model === 'gpt-live-1.1'

export function validateVoiceConfig(value) {
  if (!object(value) || !readOnly(value) || !['mock', 'openai', 'disabled'].includes(value.provider) ||
      typeof value.live_enabled !== 'boolean' || !providerModel(value) ||
      value.supported_model !== 'gpt-live-1.1' ||
      !Number.isInteger(value.max_session_seconds) || value.max_session_seconds < 1 || value.max_session_seconds > 300 ||
      (value.live_enabled && value.provider !== 'openai')) throw new VoiceError('invalid_response')
  return value
}

export function validateVoiceSession(value, request) {
  if (!object(value) || !readOnly(value) || value.session_id !== request.request_id ||
      !['mock', 'openai'].includes(value.provider) || !['mock', 'webrtc'].includes(value.mode) || !providerModel(value) ||
      !validTime(value.created_at) || !validTime(value.expires_at) || Date.parse(value.expires_at) <= Date.parse(value.created_at) ||
      Date.parse(value.expires_at) - Date.parse(value.created_at) > 300_000 ||
      !object(value.context) || value.context.snapshot_id !== request.snapshot_id ||
      value.context.decision_id !== request.decision_id || !object(value.context.verified_facts) ||
      !object(value.session) || !(value.session.id === null || (typeof value.session.id === 'string' && value.session.id.length > 0)) ||
      !object(value.transport) || value.transport.type !== value.mode ||
      (value.mode === 'mock' ? (value.provider !== 'mock' || value.transport.sdp !== null || request.sdp !== null) :
        (value.provider !== 'openai' || typeof value.transport.sdp !== 'string' || !value.transport.sdp.trim() || typeof request.sdp !== 'string'))) {
    throw new VoiceError('invalid_response')
  }
  return value
}

export function createVoiceClient({ fetch: fetcher = (...args) => globalThis.fetch(...args) } = {}) {
  async function request(path, { data, signal, keepalive = false } = {}) {
    let response
    try {
      response = await fetcher(path, { method: data === undefined ? 'GET' : 'POST', signal, keepalive,
        ...(data === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }) })
    } catch (problem) {
      if (problem?.name === 'AbortError') throw problem
      throw new VoiceError('network')
    }
    // Provider messages and credentials must never be displayed or logged.
    if (!response.ok) throw new VoiceError(response.status === 403 ? 'disabled' : 'unavailable')
    let value
    try { value = await response.json() } catch { throw new VoiceError('invalid_response') }
    if (!object(value)) throw new VoiceError('invalid_response')
    return value
  }
  return {
    async config(signal) { return validateVoiceConfig(await request('/api/voice/config', { signal })) },
    async start(data, signal) {
      if (!voiceUuid(data?.request_id) || !voiceSnapshotId(data.snapshot_id) ||
          !(data.decision_id === null || voiceUuid(data.decision_id)) ||
          !(data.sdp === null || (typeof data.sdp === 'string' && data.sdp.startsWith('v=0') && data.sdp.includes('m=audio') &&
            new TextEncoder().encode(data.sdp).length <= 65_536))) {
        throw new VoiceError('invalid_context')
      }
      return validateVoiceSession(await request('/api/voice/sessions', { data, signal }), data)
    },
    async stop(id, signal) {
      if (!voiceUuid(id)) throw new VoiceError('invalid_context')
      const value = await request(`/api/voice/sessions/${id}/stop`, { data: {}, signal, keepalive: true })
      if (value.session_id !== id || value.status !== 'stopped' || !readOnly(value)) throw new VoiceError('invalid_response')
      return value
    },
    async question(id, question, signal) {
      const text = typeof question === 'string' ? question.trim() : ''
      if (!voiceUuid(id) || !text || text.length > 1000) throw new VoiceError('invalid_context')
      const value = await request(`/api/voice/sessions/${id}/question`, { data: { question: text }, signal })
      if (!readOnly(value) || value.provider !== 'mock' || typeof value.grounded_answer !== 'string' ||
          value.grounded_answer.length > 20_000 || !Array.isArray(value.evidence_refs) ||
          !value.evidence_refs.every(item => typeof item === 'string')) throw new VoiceError('invalid_response')
      return value
    },
  }
}

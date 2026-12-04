import { expect, it, vi } from 'vitest'
import { createVoiceClient, validateVoiceConfig, validateVoiceSession } from '../src/services/voiceClient'
import { voiceAnswer, voiceConfig, voiceDecision, voicePayload, voiceRequest, voiceSession, voiceStopped } from './voiceFixtures'

const response = value => ({ ok: true, json: async () => value })
it('uses only same-origin read-only endpoints with stable request identity and frozen context', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response(voiceConfig()))
    .mockResolvedValueOnce(response(voiceSession())).mockResolvedValueOnce(response(voiceAnswer())).mockResolvedValueOnce(response(voiceStopped()))
  const client = createVoiceClient({ fetch })
  const signal = new AbortController().signal
  await client.config(signal)
  await client.start(voicePayload(), signal)
  await client.question(voiceRequest, '  Explain this snapshot  ', signal)
  await client.stop(voiceRequest, signal)
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(['/api/voice/config', '/api/voice/sessions', `/api/voice/sessions/${voiceRequest}/question`, `/api/voice/sessions/${voiceRequest}/stop`])
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual(voicePayload())
  expect(JSON.parse(fetch.mock.calls[2][1].body)).toEqual({ question: 'Explain this snapshot' })
  expect(fetch.mock.calls[3][1]).toMatchObject({ keepalive: true, signal })
  expect(client.submitOrder).toBeUndefined()
})

it.each([
  value => { value.read_only = false }, value => { value.execution_eligible = true },
  value => { value.model = 'unapproved-model' }, value => { value.max_session_seconds = 301 },
  value => { value.live_enabled = true }, value => { value.provider = 'unknown' },
])('rejects unsafe or unsupported config', mutate => {
  const value = voiceConfig(); mutate(value)
  expect(() => validateVoiceConfig(value)).toThrow()
})

it.each([
  value => { value.session_id = voiceDecision }, value => { value.context.snapshot_id = 'ds_' + 'b'.repeat(64) },
  value => { value.context.decision_id = voiceDecision }, value => { value.context.verified_facts = [] },
  value => { value.read_only = false }, value => { value.execution_eligible = true },
  value => { value.transport.type = 'webrtc' }, value => { value.transport.sdp = 'unexpected' },
  value => { value.expires_at = new Date(Date.parse(value.created_at) + 301_000).toISOString() },
  value => { value.provider = 'openai' },
])('rejects mismatched context, unsafe boundaries and contradictory session transport', mutate => {
  const value = voiceSession(); mutate(value)
  expect(() => validateVoiceSession(value, voicePayload())).toThrow()
})

it('accepts the prepared real transport only with its matching SDP exchange', () => {
  const request = voicePayload('v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n')
  expect(validateVoiceSession(voiceSession(request), request).mode).toBe('webrtc')
})

it('rejects invalid identifiers and out-of-bounds questions before any fetch', async () => {
  const fetch = vi.fn(); const client = createVoiceClient({ fetch })
  await expect(client.start({ ...voicePayload(), snapshot_id: '../orders' })).rejects.toThrow()
  await expect(client.start({ ...voicePayload(), decision_id: 'wrong' })).rejects.toThrow()
  await expect(client.start({ ...voicePayload(), sdp: 'x'.repeat(200_001) })).rejects.toThrow()
  await expect(client.question('../orders', 'hello')).rejects.toThrow()
  await expect(client.question(voiceRequest, 'x'.repeat(1001))).rejects.toThrow()
  await expect(client.stop('../orders')).rejects.toThrow()
  expect(fetch).not.toHaveBeenCalled()
})

it('keeps raw provider errors and credentials out of error messages', async () => {
  const api = createVoiceClient({ fetch: vi.fn().mockResolvedValue({ ok: false, status: 502,
    json: async () => ({ detail: 'Bearer PRIVATE_PROVIDER_SENTINEL' }) }) })
  await expect(api.config()).rejects.toMatchObject({ message: 'Voice is unavailable. Try starting a new session.' })
  const network = createVoiceClient({ fetch: vi.fn().mockRejectedValue(new Error('PRIVATE_PROVIDER_SENTINEL')) })
  await expect(network.config()).rejects.toMatchObject({ code: 'network' })
})

it('rejects malformed answers and stop records', async () => {
  const client = createVoiceClient({ fetch: vi.fn().mockResolvedValueOnce(response({ ...voiceAnswer(), execution_eligible: true }))
    .mockResolvedValueOnce(response({ ...voiceStopped(), session_id: voiceDecision })) })
  await expect(client.question(voiceRequest, 'Explain')).rejects.toThrow()
  await expect(client.stop(voiceRequest)).rejects.toThrow()
})

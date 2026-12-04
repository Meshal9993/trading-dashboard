import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import LiveVoice from '../src/components/LiveVoice.vue'
import { voiceAnswer, voiceConfig, voiceDecision, voiceRequest, voiceSession, voiceSnapshot, voiceStopped } from './voiceFixtures'

let wrapper
afterEach(async () => { wrapper?.unmount(); wrapper = null; await flushPromises(); vi.unstubAllGlobals() })
const response = value => ({ ok: true, json: async () => value })
function setup(props = {}, handler) {
  const fetch = vi.fn(handler || (async (path, options) => {
    if (path.endsWith('/config')) return response(voiceConfig())
    if (path.endsWith('/stop')) return response(voiceStopped())
    if (path.endsWith('/question')) return response(voiceAnswer())
    return response(voiceSession(JSON.parse(options.body)))
  }))
  vi.stubGlobal('fetch', fetch)
  vi.stubGlobal('crypto', { randomUUID: () => voiceRequest })
  wrapper = mount(LiveVoice, { props: { snapshotId: voiceSnapshot, cutoff: '2026-11-09T15:05:10Z', ...props } })
  return fetch
}
async function click(label) { await wrapper.findAll('button').find(button => button.text() === label).trigger('click'); await flushPromises() }

it('renders frozen read-only boundaries without accessing microphone or backend before Start', () => {
  const fetch = setup({ decisionId: voiceDecision })
  expect(fetch).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid=voice-context]').text()).toContain(voiceSnapshot)
  expect(wrapper.get('[data-testid=voice-context]').text()).toContain(voiceDecision)
  expect(wrapper.get('[data-testid=voice-context]').text()).toContain('2026-11-09T15:05:10Z')
  expect(wrapper.text()).toContain('AI speech is interpretation')
  expect(wrapper.text()).toContain('cannot place trades')
})

it('starts the default offline mock and supports grounded follow-up questions without audio', async () => {
  const getUserMedia = vi.fn(); const peer = vi.fn(); const audio = vi.fn(); const speak = vi.fn()
  vi.stubGlobal('navigator', { mediaDevices: { getUserMedia } })
  vi.stubGlobal('RTCPeerConnection', peer); vi.stubGlobal('Audio', audio); vi.stubGlobal('speechSynthesis', { speak })
  const fetch = setup()
  await click('Start voice session')
  expect(wrapper.get('[data-testid=voice-mode]').text()).toBe('Mock voice · no audio or provider connection')
  expect(wrapper.get('[data-testid=voice-status]').text()).toBe('Voice · connected')
  expect(wrapper.get('[data-testid=voice-session-id]').text()).toBe(voiceRequest)
  for (const question of ['Explain SMA', 'What is the crossover?']) {
    await wrapper.get('[aria-label="Voice question"]').setValue(question)
    await wrapper.get('[aria-label="Ask voice saved context"]').trigger('submit'); await flushPromises()
  }
  expect(wrapper.findAll('[data-testid=voice-answer]')).toHaveLength(2)
  expect(wrapper.get('[data-testid=voice-microphone]').text()).toBe('Microphone: off')
  expect(fetch.mock.calls.filter(([path]) => path.endsWith('/question'))).toHaveLength(2)
  for (const mock of [getUserMedia, peer, audio, speak]) expect(mock).not.toHaveBeenCalled()
  await click('Stop voice session')
  expect(wrapper.get('[data-testid=voice-status]').text()).toBe('Voice · stopped')
})

it('stops the old session when snapshot or decision changes and hides old evidence', async () => {
  const fetch = setup()
  await click('Start voice session')
  await wrapper.setProps({ snapshotId: 'ds_' + 'b'.repeat(64) }); await flushPromises()
  expect(fetch.mock.calls.some(([path]) => path === `/api/voice/sessions/${voiceRequest}/stop`)).toBe(true)
  expect(wrapper.find('[data-testid=voice-session-id]').exists()).toBe(false)
  expect(wrapper.get('[data-testid=voice-status]').text()).toBe('Voice · stopped')
  await click('Start voice session')
  await wrapper.setProps({ decisionId: voiceDecision }); await flushPromises()
  expect(fetch.mock.calls.filter(([path]) => path.endsWith('/stop'))).toHaveLength(2)
})

it('stops with keepalive on component unmount', async () => {
  const fetch = setup()
  await click('Start voice session')
  wrapper.unmount(); wrapper = null; await flushPromises()
  expect(fetch.mock.calls.at(-1)).toEqual([`/api/voice/sessions/${voiceRequest}/stop`, expect.objectContaining({ keepalive: true, method: 'POST' })])
})

it('shows safe disabled configuration and does not request a session', async () => {
  const fetch = setup({}, async () => response({ ...voiceConfig(true), live_enabled: false }))
  await click('Start voice session')
  expect(wrapper.get('[data-testid=voice-mode]').text()).toBe('Live voice disabled · no provider connection')
  expect(wrapper.get('[data-testid=voice-error]').text()).toContain('disabled')
  expect(fetch.mock.calls.some(([path]) => path === '/api/voice/sessions')).toBe(false)
})

import { afterEach, expect, it, vi } from 'vitest'
import { createVoiceConnection } from '../src/services/voiceConnection'
import { voiceAnswer, voiceConfig, voicePayload, voiceRequest, voiceSession, voiceSnapshot, voiceStopped } from './voiceFixtures'

const tick = async () => { for (let index = 0; index < 30; index++) await Promise.resolve() }
const deferred = () => { let resolve; let reject; const promise = new Promise((yes, no) => { resolve = yes; reject = no }); return { promise, resolve, reject } }
let connection
afterEach(async () => {
  if (connection) { const stopped = connection.stop(); await vi.runAllTimersAsync(); await stopped }
  connection = null; vi.useRealTimers(); vi.unstubAllGlobals()
})
function setup({ live = false, autoStart = true, acknowledge = true, config, media, start, audioPlay, ice = 'complete' } = {}) {
  vi.useFakeTimers()
  const track = Object.assign(new EventTarget(), { enabled: true, stop: vi.fn() })
  const stream = { getTracks: () => [track], getAudioTracks: () => [track] }
  const channel = { readyState: 'open', close: vi.fn(), send: vi.fn(value => {
    if (acknowledge && JSON.parse(value).type === 'session.close') channel.onmessage?.({ data: JSON.stringify({ type: 'session.closed' }) })
  }) }
  const emit = value => channel.onmessage?.({ data: typeof value === 'string' ? value : JSON.stringify(value) })
  const events = []
  const peer = { connectionState: 'new', iceGatheringState: ice, localDescription: null,
    addTrack: vi.fn(), createDataChannel: vi.fn(() => { events.push('channel'); return channel }),
    createOffer: vi.fn(async () => { events.push('offer'); return { type: 'offer', sdp: 'v=0\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n' } }),
    setLocalDescription: vi.fn(async value => { peer.localDescription = value }),
    setRemoteDescription: vi.fn(async () => { if (autoStart) emit({ type: 'session.started', session: { id: 'opaque-provider-session' } }) }),
    close: vi.fn(), addEventListener: vi.fn(), removeEventListener: vi.fn() }
  const audio = { play: audioPlay || vi.fn().mockResolvedValue(undefined), pause: vi.fn(), srcObject: null, muted: false, remove: vi.fn() }
  const client = { config: config || vi.fn().mockResolvedValue(voiceConfig(live)),
    start: start || vi.fn(async request => voiceSession(request)), stop: vi.fn().mockResolvedValue(voiceStopped()),
    question: vi.fn().mockResolvedValue(voiceAnswer()) }
  const mediaDevices = { getUserMedia: media || vi.fn().mockResolvedValue(stream) }
  const createPeer = vi.fn(() => peer)
  const createAudio = vi.fn(() => audio)
  const createMediaStream = vi.fn(tracks => ({ getTracks: () => tracks }))
  connection = createVoiceConnection({ client, mediaDevices, createPeer, createAudio, createMediaStream, randomUUID: () => voiceRequest })
  return { client, mediaDevices, createPeer, createAudio, createMediaStream, track, stream, channel, peer, audio, emit, events }
}

it('runs default mock questions without microphone, RTC, audio, or speech synthesis', async () => {
  const test = setup()
  const speak = vi.fn(); vi.stubGlobal('speechSynthesis', { speak })
  await connection.start(voiceSnapshot)
  expect(connection.getState()).toMatchObject({ status: 'connected', mode: 'mock', microphoneEnabled: false })
  expect(test.client.start).toHaveBeenCalledWith(voicePayload(), expect.any(AbortSignal))
  await connection.question('Explain the crossover')
  expect(connection.getState().messages[0]).toMatchObject({ question: 'Explain the crossover', grounded_answer: voiceAnswer().grounded_answer })
  expect(test.mediaDevices.getUserMedia).not.toHaveBeenCalled()
  expect(test.createPeer).not.toHaveBeenCalled(); expect(test.createAudio).not.toHaveBeenCalled(); expect(speak).not.toHaveBeenCalled()
})

it('negotiates the channel before the offer and waits for session.started without sending session.start', async () => {
  const test = setup({ live: true, autoStart: false })
  const starting = connection.start(voiceSnapshot)
  await tick()
  expect(test.events).toEqual(['channel', 'offer'])
  expect(test.peer.setRemoteDescription).toHaveBeenCalledWith({ type: 'answer', sdp: 'answer-sdp' })
  expect(connection.getState().status).toBe('starting')
  test.emit({ type: 'session.started', session: { id: 'opaque-provider-session' } })
  await starting
  expect(connection.getState().status).toBe('connected')
  expect(test.channel.send).not.toHaveBeenCalled()
})

it('appends official transcript fragments as interpretation and ignores untrusted tool events', async () => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  test.emit({ type: 'session.input_transcript.delta', delta: 'Explain ', start_ms: 0, end_ms: 100 })
  test.emit({ type: 'session.input_transcript.delta', delta: 'SMA', start_ms: 100, end_ms: 200 })
  test.emit({ type: 'session.output_transcript.delta', delta: 'Saved signal.', start_ms: 200, end_ms: 300 })
  test.emit({ type: 'response.function_call_arguments.done', name: 'submit_order', arguments: '{"action":"BUY"}' })
  expect(connection.getState()).toMatchObject({ inputTranscript: 'Explain SMA', outputTranscript: 'Saved signal.', status: 'connected' })
  expect(test.channel.send).not.toHaveBeenCalled()
  expect(test.client.question).not.toHaveBeenCalled()
})

it('releases microphone immediately, sends session.close, and records acknowledged closure', async () => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  const stopped = connection.stop()
  expect(test.track.enabled).toBe(false); expect(test.track.stop).toHaveBeenCalled()
  expect(test.channel.send).toHaveBeenCalledWith(JSON.stringify({ type: 'session.close' }))
  await stopped
  expect(test.peer.close).toHaveBeenCalled(); expect(test.audio.srcObject).toBe(null)
  expect(connection.getState()).toMatchObject({ status: 'stopped', finalization: 'confirmed', microphoneEnabled: false })
  expect(test.client.stop).toHaveBeenCalledWith(voiceRequest, expect.any(AbortSignal))
})

it('bounds provider finalization without retaining a microphone and reports unconfirmed closure', async () => {
  const test = setup({ live: true, acknowledge: false })
  await connection.start(voiceSnapshot)
  const stopped = connection.stop()
  expect(test.track.stop).toHaveBeenCalled()
  expect(test.peer.close).not.toHaveBeenCalled()
  await vi.advanceTimersByTimeAsync(600); await stopped
  expect(test.peer.close).toHaveBeenCalled()
  expect(connection.getState().finalization).toBe('unconfirmed')
})

it('does not request media when live provider is disabled', async () => {
  const test = setup({ config: vi.fn().mockResolvedValue({ ...voiceConfig(true), live_enabled: false }) })
  await connection.start(voiceSnapshot)
  expect(test.mediaDevices.getUserMedia).not.toHaveBeenCalled()
  expect(connection.getState().error).toContain('disabled')
})

it('sanitizes permission denial and closes startup without opening a peer', async () => {
  const test = setup({ live: true, media: vi.fn().mockRejectedValue(Object.assign(new Error('PRIVATE_SENTINEL'), { name: 'NotAllowedError' })) })
  await connection.start(voiceSnapshot)
  expect(connection.getState().error).toContain('permission was denied')
  expect(connection.getState().error).not.toContain('PRIVATE_SENTINEL')
  expect(test.createPeer).not.toHaveBeenCalled()
})

it('stops late microphone tracks if permission resolves after Stop and tombstones the known UUID', async () => {
  const pending = deferred()
  const test = setup({ live: true, media: vi.fn(() => pending.promise) })
  const starting = connection.start(voiceSnapshot)
  await tick(); await connection.stop()
  pending.resolve(test.stream); await tick(); await starting
  expect(test.track.stop).toHaveBeenCalled()
  expect(test.track.enabled).toBe(false)
  expect(test.createPeer).not.toHaveBeenCalled()
  expect(test.client.stop).toHaveBeenCalledWith(voiceRequest, expect.any(AbortSignal))
  expect(connection.getState().status).toBe('stopped')
})

it('stops startup before media when configuration resolves after Stop', async () => {
  const pending = deferred(); const test = setup({ live: true, config: vi.fn(() => pending.promise) })
  const starting = connection.start(voiceSnapshot)
  await connection.stop(); pending.resolve(voiceConfig(true)); await starting
  expect(test.mediaDevices.getUserMedia).not.toHaveBeenCalled()
})

it('rejects late SDP replies after Stop and never opens remote audio', async () => {
  const pending = deferred(); const test = setup({ live: true, start: vi.fn(() => pending.promise) })
  const starting = connection.start(voiceSnapshot)
  await tick(); await connection.stop()
  pending.resolve(voiceSession(voicePayload('offer-sdp'))); await starting
  expect(test.peer.setRemoteDescription).not.toHaveBeenCalled()
  expect(test.track.stop).toHaveBeenCalled()
  expect(connection.getState().status).toBe('stopped')
})

it.each(['failed', 'disconnected'])('closes resources on peer %s without displaying provider errors', async state => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  test.peer.connectionState = state; test.peer.onconnectionstatechange()
  await tick()
  expect(test.track.stop).toHaveBeenCalled()
  expect(connection.getState().status).toBe('error')
  expect(connection.getState().error).toContain('interrupted')
})

it('closes on browser offline and on unexpected channel close', async () => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  globalThis.dispatchEvent(new Event('offline')); await tick()
  expect(test.track.stop).toHaveBeenCalled()
  expect(connection.getState().status).toBe('error')
})

it('fails malformed channel JSON and malformed official transcript closed', async () => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  test.emit('{broken'); await tick()
  expect(test.track.stop).toHaveBeenCalled()
  expect(connection.getState().error).toContain('unsupported event')
})

it('releases media after bounded ICE gathering and session-start timeouts', async () => {
  const test = setup({ live: true, ice: 'gathering' })
  const starting = connection.start(voiceSnapshot)
  await tick(); await vi.advanceTimersByTimeAsync(10_000); await starting
  expect(test.client.start).not.toHaveBeenCalled()
  expect(test.track.stop).toHaveBeenCalled()
  expect(connection.getState().error).toContain('timed out')
})

it('requires session.started acknowledgement before the setup deadline', async () => {
  const test = setup({ live: true, autoStart: false })
  const starting = connection.start(voiceSnapshot)
  await tick(); await vi.advanceTimersByTimeAsync(15_000); await starting
  expect(test.track.stop).toHaveBeenCalled()
  expect(test.channel.send).not.toHaveBeenCalled()
  expect(connection.getState().error).toContain('timed out')
})

it('expires sessions at the saved server cutoff and releases media', async () => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  await vi.advanceTimersByTimeAsync(300_000)
  expect(test.track.stop).toHaveBeenCalled()
  expect(connection.getState().error).toContain('expired')
  expect(connection.getState().status).toBe('error')
})

it('supports explicit playback retry, microphone mute, and output mute', async () => {
  const play = vi.fn().mockRejectedValueOnce(new Error('blocked')).mockResolvedValue(undefined)
  const test = setup({ live: true, audioPlay: play })
  await connection.start(voiceSnapshot)
  test.peer.ontrack({ streams: [test.stream] }); await tick()
  expect(connection.getState().autoplayBlocked).toBe(true)
  await connection.resumeAudio(); expect(connection.getState().autoplayBlocked).toBe(false)
  connection.toggleMicrophone(); expect(test.track.enabled).toBe(false)
  connection.toggleMicrophone(); expect(test.track.enabled).toBe(true)
  connection.toggleSpeaker(); expect(test.audio.muted).toBe(true)
  connection.toggleSpeaker(); expect(test.audio.muted).toBe(false)
})

it('plays streamless remote audio tracks and releases the received stream on cleanup', async () => {
  const test = setup({ live: true })
  const remoteTrack = { enabled: true, stop: vi.fn() }
  await connection.start(voiceSnapshot)
  test.peer.ontrack({ track: remoteTrack, streams: [] }); await tick()
  expect(test.createMediaStream).toHaveBeenCalledWith([remoteTrack])
  expect(test.audio.play).toHaveBeenCalled()
  expect(test.audio.srcObject.getTracks()).toEqual([remoteTrack])
  await connection.stop()
  expect(remoteTrack.stop).toHaveBeenCalled()
})

it('fails closed if the microphone ends after permission is revoked', async () => {
  const test = setup({ live: true })
  await connection.start(voiceSnapshot)
  test.track.dispatchEvent(new Event('ended')); await tick()
  expect(connection.getState().status).toBe('error')
  expect(test.track.stop).toHaveBeenCalled(); expect(test.peer.close).toHaveBeenCalled()
})

it('discards late mock answers when context is stopped', async () => {
  const test = setup(); const answer = deferred(); test.client.question.mockReturnValue(answer.promise)
  await connection.start(voiceSnapshot)
  const question = connection.question('Explain')
  await connection.stop('context_changed')
  answer.resolve(voiceAnswer()); await question
  expect(connection.getState().messages).toEqual([])
})

it('bounds backend Stop even if an unavailable transport ignores cancellation', async () => {
  const test = setup(); test.client.stop.mockReturnValue(new Promise(() => {}))
  await connection.start(voiceSnapshot)
  const stopped = connection.stop()
  await vi.advanceTimersByTimeAsync(3000); await stopped
  expect(connection.getState().status).toBe('stopped')
})

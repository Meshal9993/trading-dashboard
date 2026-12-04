import { createVoiceClient, VoiceError, voiceSnapshotId, voiceUuid } from './voiceClient'

const stopTracks = stream => stream?.getTracks?.().forEach(track => { track.enabled = false; track.stop() })
const aborted = () => Object.assign(new Error('Stopped'), { name: 'AbortError' })

// Owns every browser resource for one explicitly started, frozen-context session.
// Provider data is display-only: this module has no tool dispatcher or order client.
export function createVoiceConnection({
  client = createVoiceClient(),
  mediaDevices = globalThis.navigator?.mediaDevices,
  createPeer = () => new globalThis.RTCPeerConnection(),
  createAudio = () => new globalThis.Audio(),
  createMediaStream = tracks => new globalThis.MediaStream(tracks),
  randomUUID = () => globalThis.crypto.randomUUID(),
  now = () => Date.now(),
  onChange = () => {},
} = {}) {
  let active = null
  let generation = 0
  let state = { status: 'idle', mode: null, config: null, session: null, error: '',
    microphoneEnabled: false, speakerMuted: false, autoplayBlocked: false,
    inputTranscript: '', outputTranscript: '', messages: [], finalization: null, questionPending: false }
  const publish = patch => { state = { ...state, ...patch }; onChange(state) }
  const current = run => active === run && generation === run.generation && !run.controller.signal.aborted
  function bounded(promise, run, milliseconds = 15_000) {
    return new Promise((resolve, reject) => {
      const signal = run.controller.signal
      if (signal.aborted) { reject(aborted()); return }
      const timer = setTimeout(() => finish(reject, new VoiceError('timeout')), milliseconds)
      const abort = () => finish(reject, aborted())
      function finish(handler, value) { clearTimeout(timer); signal.removeEventListener('abort', abort); handler(value) }
      signal.addEventListener('abort', abort, { once: true })
      Promise.resolve(promise).then(value => finish(resolve, value), problem => finish(reject, problem))
    })
  }
  function cleanup(run) {
    clearTimeout(run.expiry)
    clearTimeout(run.closeTimer)
    globalThis.removeEventListener?.('offline', run.offline)
    stopTracks(run.stream)
    run.stream?.getTracks?.().forEach(track => track.removeEventListener?.('ended', run.microphoneEnded))
    stopTracks(run.remoteStream)
    if (run.audio) { run.audio.pause(); run.audio.srcObject = null; run.audio.remove?.() }
    if (run.channel) { run.channel.onmessage = null; run.channel.onclose = null; run.channel.onerror = null; run.channel.close() }
    if (run.peer) { run.peer.onconnectionstatechange = null; run.peer.ontrack = null; run.peer.close() }
  }
  async function stop(reason = 'stopped', confirmed = false) {
    const run = active
    if (!run) return
    if (run.stopPromise) return run.stopPromise
    // Release the microphone before waiting for any HTTP or provider acknowledgement.
    run.stopping = true
    generation++
    run.controller.abort()
    clearTimeout(run.expiry)
    stopTracks(run.stream)
    if (run.audio) { run.audio.pause(); run.audio.srcObject = null }
    publish({ status: 'stopping', microphoneEnabled: false, questionPending: false,
      error: ['stopped', 'closed', 'context_changed'].includes(reason) ? '' : new VoiceError(reason).message })
    run.stopPromise = (async () => {
      let providerClosed = confirmed
      const finalization = new Promise(resolve => {
        run.closed = () => { providerClosed = true; resolve() }
        run.closeTimer = setTimeout(resolve, 600)
      })
      if (!confirmed && run.started && run.channel?.readyState === 'open') {
        try { run.channel.send(JSON.stringify({ type: 'session.close' })) } catch { /* Local cleanup still completes. */ }
      } else { clearTimeout(run.closeTimer); run.closed = null }
      // A UUID is reserved before startup, so Stop also tombstones an in-flight exchange.
      const stopController = new AbortController()
      let stopTimer
      const stopDeadline = new Promise(resolve => { stopTimer = setTimeout(() => { stopController.abort(); resolve() }, 3000) })
      const backendStop = run.requestId ? Promise.race([
        Promise.resolve().then(() => client.stop(run.requestId, stopController.signal)).catch(() => null), stopDeadline,
      ]) : Promise.resolve()
      if (!confirmed && run.started && run.channel?.readyState === 'open') await finalization
      cleanup(run)
      await backendStop
      clearTimeout(stopTimer)
      if (active === run) {
        active = null
        publish({ status: ['stopped', 'closed', 'context_changed'].includes(reason) ? 'stopped' : 'error',
          autoplayBlocked: false, finalization: run.peer && state.mode === 'webrtc' ? (providerClosed ? 'confirmed' : 'unconfirmed') : null })
      }
    })()
    return run.stopPromise
  }
  function onEvent(run, event) {
    if (active !== run) return
    let value
    try {
      if (typeof event.data !== 'string' || event.data.length > 64_000) throw new Error()
      value = JSON.parse(event.data)
      if (!value || typeof value !== 'object' || Array.isArray(value) || typeof value.type !== 'string') throw new Error()
    } catch { if (!run.stopping) void stop('invalid_event'); return }
    if (value.type === 'session.closed') {
      if (run.stopping) run.closed?.()
      else void stop('closed', true)
      return
    }
    if (!current(run)) return
    if (value.type === 'session.started') {
      if (run.started) return
      if (value.session?.id && state.session?.session.id && value.session.id !== state.session.session.id) { void stop('invalid_event'); return }
      run.started = true
      run.startedResolve()
    } else if (value.type === 'error') {
      void stop('network')
    } else if (['session.input_transcript.delta', 'session.output_transcript.delta'].includes(value.type)) {
      if (!run.started || typeof value.delta !== 'string' || value.delta.length > 10_000 ||
          !Number.isFinite(value.start_ms) || !Number.isFinite(value.end_ms) ||
          value.start_ms < 0 || value.end_ms < value.start_ms || value.end_ms > 300_000) {
        void stop('invalid_event'); return
      }
      const key = value.type === 'session.input_transcript.delta' ? 'inputTranscript' : 'outputTranscript'
      publish({ [key]: (state[key] + value.delta).slice(-20_000) })
    }
    // Unknown events (including every function/tool event) are deliberately inert.
  }
  async function start(snapshotId, decisionId = null) {
    if (active) return
    if (!voiceSnapshotId(snapshotId) || !(decisionId === null || voiceUuid(decisionId))) {
      publish({ status: 'error', error: new VoiceError('invalid_context').message }); return
    }
    const run = { generation: ++generation, controller: new AbortController(), requestId: randomUUID(), started: false }
    active = run
    run.offline = () => { if (current(run)) void stop('network') }
    globalThis.addEventListener?.('offline', run.offline)
    publish({ status: 'starting', mode: null, config: null, session: null, error: '', microphoneEnabled: false,
      autoplayBlocked: false, speakerMuted: false, inputTranscript: '', outputTranscript: '', messages: [], finalization: null })
    try {
      const config = await bounded(client.config(run.controller.signal), run)
      if (!current(run)) return
      publish({ config, mode: config.provider === 'mock' ? 'mock' : 'webrtc' })
      if (config.provider === 'disabled' || (config.provider === 'openai' && !config.live_enabled)) throw new VoiceError('disabled')
      let sdp = null
      if (config.provider === 'openai') {
        if (!mediaDevices?.getUserMedia) throw new VoiceError('unsupported')
        let stream
        try {
          const pendingMedia = mediaDevices.getUserMedia({ audio: true, video: false })
          Promise.resolve(pendingMedia).then(value => { if (!current(run)) stopTracks(value) }, () => {})
          stream = await bounded(pendingMedia, run, 30_000)
        } catch (problem) {
          if (['NotAllowedError', 'PermissionDeniedError', 'SecurityError'].includes(problem?.name)) throw new VoiceError('permission_denied')
          throw problem
        }
        if (!current(run)) { stopTracks(stream); return }
        run.stream = stream
        run.microphoneEnded = () => { if (current(run)) void stop('network') }
        stream.getTracks().forEach(track => track.addEventListener?.('ended', run.microphoneEnded))
        publish({ microphoneEnabled: true })
        try { run.peer = createPeer(); run.audio = createAudio() } catch { throw new VoiceError('unsupported') }
        run.audio.autoplay = true
        stream.getTracks().forEach(track => run.peer.addTrack(track, stream))
        run.peer.ontrack = event => {
          if (!current(run)) return
          try {
            run.remoteStream = event.streams?.[0] || (event.track ? createMediaStream([event.track]) : null)
            if (!run.remoteStream) throw new Error()
            run.audio.srcObject = run.remoteStream
          } catch { void stop('unsupported'); return }
          Promise.resolve().then(() => run.audio.play()).then(() => {
            if (current(run)) publish({ autoplayBlocked: false })
          }, () => { if (current(run)) publish({ autoplayBlocked: true }) })
        }
        run.peer.onconnectionstatechange = () => {
          if (current(run) && ['failed', 'disconnected', 'closed'].includes(run.peer.connectionState)) void stop('network')
        }
        // GPT-Live negotiates the data channel in the initial offer. No session.start event exists.
        run.channel = run.peer.createDataChannel('oai-events')
        run.channel.onmessage = event => onEvent(run, event)
        run.channel.onclose = () => { if (current(run)) void stop('network') }
        run.channel.onerror = () => { if (current(run)) void stop('network') }
        run.startedPromise = new Promise(resolve => { run.startedResolve = resolve })
        const offer = await bounded(run.peer.createOffer(), run)
        await bounded(run.peer.setLocalDescription(offer), run)
        if (run.peer.iceGatheringState !== 'complete') {
          const ice = new Promise(resolve => {
            const changed = () => {
              if (run.peer.iceGatheringState === 'complete') { run.peer.removeEventListener('icegatheringstatechange', changed); resolve() }
            }
            run.peer.addEventListener('icegatheringstatechange', changed)
            run.controller.signal.addEventListener('abort', () => run.peer.removeEventListener('icegatheringstatechange', changed), { once: true })
          })
          await bounded(ice, run, 10_000)
        }
        sdp = run.peer.localDescription?.sdp
        if (typeof sdp !== 'string' || !sdp.trim()) throw new VoiceError('invalid_response')
      }
      const session = await bounded(client.start({ request_id: run.requestId, snapshot_id: snapshotId, decision_id: decisionId, sdp }, run.controller.signal), run, 20_000)
      if (!current(run)) return
      if ((config.provider === 'mock') !== (session.mode === 'mock')) throw new VoiceError('invalid_response')
      publish({ session })
      const remaining = Math.min(Date.parse(session.expires_at) - now(), config.max_session_seconds * 1000)
      if (remaining <= 0) throw new VoiceError('expired')
      run.expiry = setTimeout(() => { if (current(run)) void stop('expired') }, remaining)
      if (session.mode === 'webrtc') {
        await bounded(run.peer.setRemoteDescription({ type: 'answer', sdp: session.transport.sdp }), run)
        await bounded(run.startedPromise, run)
      }
      if (current(run)) publish({ status: 'connected' })
    } catch (problem) {
      if (!current(run)) return
      await stop(problem instanceof VoiceError ? problem.code : 'unavailable')
    }
  }
  async function question(text) {
    const run = active
    if (!run || !current(run) || state.status !== 'connected' || state.mode !== 'mock' || state.questionPending) return
    publish({ questionPending: true, error: '' })
    try {
      const answer = await bounded(client.question(run.requestId, text, run.controller.signal), run)
      if (current(run)) publish({ messages: [...state.messages, { question: text, ...answer }].slice(-30) })
    } catch (problem) {
      if (current(run)) publish({ error: (problem instanceof VoiceError ? problem : new VoiceError()).message })
    } finally { if (current(run)) publish({ questionPending: false }) }
  }
  function toggleMicrophone() {
    if (!active?.stream || state.status !== 'connected') return
    const enabled = !state.microphoneEnabled
    active.stream.getAudioTracks().forEach(track => { track.enabled = enabled })
    publish({ microphoneEnabled: enabled })
  }
  function toggleSpeaker() {
    if (!active?.audio) return
    active.audio.muted = !state.speakerMuted
    publish({ speakerMuted: active.audio.muted })
  }
  async function resumeAudio() {
    const run = active
    if (!run?.audio || !current(run)) return
    try { await run.audio.play(); if (current(run)) publish({ autoplayBlocked: false }) }
    catch { if (current(run)) publish({ autoplayBlocked: true }) }
  }
  return { start, stop, question, toggleMicrophone, toggleSpeaker, resumeAudio, getState: () => state }
}

import { spawn, spawnSync } from 'node:child_process'
import { createWriteStream } from 'node:fs'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { join } from 'node:path'
import { finished } from 'node:stream/promises'
import { setTimeout as delay } from 'node:timers/promises'
import assert from 'node:assert/strict'

const [frontendUrl, backendUrl, chromePath, profileDir, outputDir] = process.argv.slice(2)
assert(frontendUrl && backendUrl && chromePath && profileDir && outputDir,
  'Expected frontend URL, backend URL, Chrome executable, profile directory, and evidence directory')
for (const address of [frontendUrl, backendUrl]) {
  const url = new URL(address)
  assert(url.protocol === 'http:' && ['127.0.0.1', 'localhost'].includes(url.hostname),
    'The smoke test must use locally hosted fixture services')
}

async function waitFor(label, check, timeout = 12_000) {
  const deadline = Date.now() + timeout
  let lastError
  do {
    try {
      const result = await check()
      if (result) return result
    } catch (error) {
      lastError = error
    }
    await delay(100)
  } while (Date.now() < deadline)
  throw new Error(`Timed out waiting for ${label}${lastError ? `: ${lastError.message}` : ''}`)
}

async function fetchOk(url, options) {
  const response = await fetch(url, { ...options, signal: AbortSignal.timeout(5_000) })
  if (!response.ok) throw new Error(`${url} returned ${response.status}: ${await response.text()}`)
  return response
}

async function openDevTools(address) {
  const socket = new WebSocket(address)
  const pending = new Map()
  const pageExceptions = []
  let commandId = 0
  socket.addEventListener('message', ({ data }) => {
    const message = JSON.parse(data)
    if (message.method === 'Runtime.exceptionThrown') {
      const { exception, text } = message.params.exceptionDetails
      pageExceptions.push(exception?.description ?? text)
    }
    const command = pending.get(message.id)
    if (command) {
      if (message.error) command.reject(new Error(message.error.message))
      else command.resolve(message.result)
    }
  })
  socket.addEventListener('close', () => {
    for (const command of pending.values()) command.reject(new Error('Chrome DevTools disconnected'))
  })
  try {
    await new Promise((resolve, reject) => {
      const timer = setTimeout(() => reject(new Error('Chrome DevTools connection timed out')), 5_000)
      socket.addEventListener('open', () => { clearTimeout(timer); resolve() }, { once: true })
      socket.addEventListener('error', () => {
        clearTimeout(timer)
        reject(new Error('Could not connect to Chrome DevTools'))
      }, { once: true })
    })
  } catch (error) {
    socket.close()
    throw error
  }
  return {
    close: () => socket.close(),
    pageExceptions,
    send(method, params = {}) {
      const id = ++commandId
      let timer
      return new Promise((resolve, reject) => {
        timer = setTimeout(() => reject(new Error(`Chrome DevTools timed out in ${method}`)), 5_000)
        pending.set(id, { resolve, reject })
        socket.send(JSON.stringify({ id, method, params }))
      }).finally(() => {
        clearTimeout(timer)
        pending.delete(id)
      })
    },
  }
}

async function stopChrome(chrome, exited) {
  if (chrome.exitCode !== null || chrome.signalCode !== null || chrome.pid === undefined) return
  chrome.kill()
  if (!await Promise.race([exited.then(() => true), delay(2_000, false, { ref: false })])) {
    chrome.kill('SIGKILL')
    await exited
  }
}

await mkdir(outputDir, { recursive: true })
const startupTimeout = 45_000
const version = spawnSync(chromePath, ['--version'], { encoding: 'utf8', timeout: 5_000 })
const diagnostics = {
  executable: chromePath,
  version: (version.stdout || version.stderr || '').trim(),
  versionError: version.error?.message ?? null,
  startupTimeoutMs: startupTimeout,
}
await writeFile(join(outputDir, 'chrome-startup.json'), JSON.stringify(diagnostics, null, 2))
const startupStarted = Date.now()
const chrome = spawn(chromePath, [
  '--headless=new', '--disable-background-networking', '--disable-dev-shm-usage', '--no-first-run',
  '--no-default-browser-check', '--no-proxy-server',
  '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE localhost, EXCLUDE 127.0.0.1',
  '--remote-debugging-address=127.0.0.1', '--remote-debugging-port=0', `--user-data-dir=${profileDir}`,
  '--window-size=1440,1140', 'about:blank',
], { stdio: ['ignore', 'ignore', 'pipe'] })
const chromeLogFile = createWriteStream(join(outputDir, 'chrome.log'))
chrome.stderr.pipe(chromeLogFile)
let chromeLog = ''
chrome.stderr.on('data', chunk => { chromeLog = (chromeLog + chunk).slice(-3000) })
let launchError
const exited = new Promise(resolve => {
  chrome.once('exit', resolve)
  chrome.once('error', error => { launchError = error; resolve() })
})
let devtools

async function page(callback, ...args) {
  const { result, exceptionDetails } = await devtools.send('Runtime.evaluate', {
    expression: `(${callback.toString()})(...${JSON.stringify(args)})`,
    awaitPromise: true,
    returnByValue: true,
  })
  if (exceptionDetails) throw new Error(exceptionDetails.exception?.description ?? exceptionDetails.text)
  return result.value
}

const text = testId => page(id => document.querySelector(`[data-testid="${id}"]`)?.textContent.trim(), testId)
const table = caption => page(name => [...document.querySelectorAll('caption')]
  .find(item => item.textContent.trim() === name)?.parentElement.innerText, caption)
const click = label => waitFor(`enabled ${label} button`, () => page(name => {
  const button = [...document.querySelectorAll('button')]
    .find(item => !item.disabled && item.textContent.trim() === name && item.getClientRects().length)
  if (!button) return false
  button.click()
  return true
}, label))
const setFields = (selector, fields) => page((scope, values) => {
  const container = document.querySelector(scope)
  for (const [label, value] of Object.entries(values)) {
    const input = [...(container?.querySelectorAll('label') ?? [])]
      .find(item => item.textContent.trim() === label)?.querySelector('input')
    if (!input) throw new Error(`Missing ${label} input in ${scope}`)
    input.value = value
    input.dispatchEvent(new Event('input', { bubbles: true }))
  }
}, selector, fields)

async function screenshot(name, selector) {
  if (selector) {
    await page(async target => {
      document.querySelector(target).scrollIntoView({ block: 'start', behavior: 'instant' })
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
    }, selector)
  }
  const { data } = await devtools.send('Page.captureScreenshot', { format: 'png' })
  await writeFile(join(outputDir, `${name}.png`), Buffer.from(data, 'base64'))
}

// Installed before Vue loads. These doubles never access audio hardware, open a
// peer connection, or contact a model. Real browser DOM, timers and UI hooks run.
function installOfflineVoiceDoubles() {
  const RealDate = Date
  const realSetTimeout = window.setTimeout.bind(window)
  const realClearTimeout = window.clearTimeout.bind(window)
  const longTimers = new Map()
  const clock = { offset: Date.parse('2026-11-09T15:05:10Z') - RealDate.now() }
  class FixtureDate extends RealDate {
    constructor(...args) { super(...(args.length ? args : [RealDate.now() + clock.offset])) }
    static now() { return RealDate.now() + clock.offset }
  }
  window.Date = FixtureDate
  window.setTimeout = (callback, milliseconds, ...args) => {
    const timer = realSetTimeout(() => { longTimers.delete(timer); callback(...args) }, milliseconds)
    if (milliseconds >= 200_000 && milliseconds <= 300_000) longTimers.set(timer, { at: FixtureDate.now() + milliseconds, callback: () => callback(...args) })
    return timer
  }
  window.clearTimeout = timer => { longTimers.delete(timer); realClearTimeout(timer) }
  const state = { mode: 'normal', micRequests: 0, tracks: [], peers: [], channels: [],
    advanceClock(ms) {
      clock.offset += ms
      for (const [timer, value] of [...longTimers]) if (value.at <= FixtureDate.now()) {
        window.clearTimeout(timer); value.callback()
      }
    },
    resetClock() { clock.offset = RealDate.parse('2026-11-09T15:05:10Z') - RealDate.now() },
    interrupt() { const peer = this.peers.at(-1); peer.connectionState = 'disconnected'; peer.fire('connectionstatechange') },
    emit(message) { this.channels.at(-1)?.message(message) },
    summary() { return { micRequests: this.micRequests, tracks: this.tracks.length,
      stoppedTracks: this.tracks.filter(track => track.stopped).length,
      peers: this.peers.length, closedPeers: this.peers.filter(peer => peer.closed).length,
      channels: this.channels.length, closedChannels: this.channels.filter(channel => channel.closed).length,
      sent: this.channels.flatMap(channel => channel.sent) } },
  }
  class FixtureEvents extends EventTarget {
    fire(type, event = new Event(type)) { this.dispatchEvent(event); this[`on${type}`]?.(event) }
  }
  class FixtureChannel extends FixtureEvents {
    constructor() { super(); this.readyState = 'connecting'; this.sent = []; this.closed = false; state.channels.push(this) }
    send(value) {
      const message = JSON.parse(value)
      this.sent.push(message)
      if (message.type === 'session.close') setTimeout(() => this.message({ type: 'session.closed' }), 10)
    }
    message(value) { this.fire('message', new MessageEvent('message', { data: JSON.stringify(value) })) }
    close() { this.closed = true; this.readyState = 'closed' }
  }
  class FixturePeer extends FixtureEvents {
    constructor() {
      super(); this.connectionState = 'new'; this.iceConnectionState = 'new';
      this.iceGatheringState = 'complete'; this.closed = false; this.senders = []; state.peers.push(this)
    }
    createDataChannel() { this.channel = new FixtureChannel(); return this.channel }
    addTrack(track) { this.senders.push({ track }); return this.senders.at(-1) }
    getSenders() { return this.senders }
    getReceivers() { return [] }
    removeTrack() {}
    async createOffer() { return { type: 'offer', sdp: 'v=0\r\ns=Offline browser WebRTC offer\r\nm=audio 9 UDP/TLS/RTP/SAVPF 111\r\n' } }
    async setLocalDescription(value) { this.localDescription = value }
    async setRemoteDescription(value) {
      this.remoteDescription = value
      setTimeout(() => {
        if (this.closed) return
        this.connectionState = state.mode === 'connection-fail' ? 'failed' : 'connected'
        this.fire('connectionstatechange')
        if (state.mode === 'connection-fail') return
        this.channel.readyState = 'open'; this.channel.fire('open')
        this.channel.message({ type: 'session.started' })
      }, 5)
    }
    close() { this.closed = true; this.connectionState = 'closed' }
  }
  const media = { async getUserMedia() {
    state.micRequests++
    if (state.mode === 'permission-denied') throw new DOMException('Offline permission-denial fixture', 'NotAllowedError')
    const track = { kind: 'audio', enabled: true, stopped: false, readyState: 'live',
      stop() { this.stopped = true; this.readyState = 'ended' } }
    state.tracks.push(track)
    return { getTracks: () => [track], getAudioTracks: () => [track] }
  } }
  Object.defineProperty(navigator, 'mediaDevices', { configurable: true, value: media })
  window.RTCPeerConnection = FixturePeer
  window.RTCSessionDescription = class { constructor(value) { Object.assign(this, value) } }
  HTMLMediaElement.prototype.play = async function () {}
  HTMLMediaElement.prototype.pause = function () {}
  window.__voiceEvidence = state
}

try {
  const target = await Promise.race([
    waitFor('a local Chrome page target', async () => {
      const portFile = await readFile(join(profileDir, 'DevToolsActivePort'), 'utf8')
      const [port] = portFile.split('\n')
      const response = await fetchOk(`http://127.0.0.1:${port}/json/list`)
      return (await response.json()).find(item => item.type === 'page')?.webSocketDebuggerUrl
    }, startupTimeout),
    exited.then(() => { throw launchError ?? new Error(chromeLog || `Chrome exited with code ${chrome.exitCode}`) }),
  ])
  diagnostics.startupElapsedMs = Date.now() - startupStarted
  await writeFile(join(outputDir, 'chrome-startup.json'), JSON.stringify(diagnostics, null, 2))
  console.log(`Chrome debugging target ready after ${diagnostics.startupElapsedMs} ms.`)
  devtools = await openDevTools(target)
  await devtools.send('Page.enable')
  await devtools.send('Runtime.enable')
  await devtools.send('Page.addScriptToEvaluateOnNewDocument', { source: `(${installOfflineVoiceDoubles.toString()})()` })
  const { errorText } = await devtools.send('Page.navigate', { url: frontendUrl })
  assert(!errorText, errorText)
  const request = async (path, body) => (await fetchOk(new URL(path, backendUrl), body === undefined ? undefined : {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body),
  })).json()
  const mode = name => request(`/test/stage5/mode/${name}`, {})
  const resourceState = () => page(() => window.__voiceEvidence.summary())
  const chooseBrowserMode = name => page(value => { window.__voiceEvidence.mode = value }, name)
  const status = () => text('voice-status')
  const stopped = () => waitFor('voice stopped', async () => /stopped|idle|expired|error|denied|failed|interrupted/i.test(await status()))
  const assertReleased = async () => {
    await waitFor('all microphone and peer resources released', async () => {
      const resources = await resourceState()
      return resources.tracks === resources.stoppedTracks && resources.peers === resources.closedPeers &&
        resources.channels === resources.closedChannels
    })
  }
  const loadSaved = async (id, kind = 'snapshot') => {
    await waitFor(`saved ${kind} input`, () => page((value, type) => {
      const input = document.querySelector(`form[aria-label="Load saved ${type}"] input`)
      if (!input) return false
      input.value = value; input.dispatchEvent(new Event('input', { bubbles: true })); return true
    }, id, kind))
    await click(`Load ${kind}`)
    await waitFor(`selected saved ${kind}`, () => kind === 'snapshot' ? text('snapshot-id').then(value => value === id) :
      page(value => document.querySelector('[aria-label="Saved decision"] code')?.textContent.trim() === value, id))
  }

  await click('Live dashboard')
  await setFields('.sma-periods', { 'Short SMA period': '2', 'Long SMA period': '3' })
  await click('Apply SMA periods')
  await click('Freeze latest completed snapshot')
  const snapshotId = await waitFor('frozen context', () => text('snapshot-id'))
  const snapshot = await request(`/api/decision-snapshots/${snapshotId}`)
  assert.equal(snapshot.candle.close, 19)
  await click('Request decision')
  const decisionId = await waitFor('saved analyst result', () => page(() =>
    document.querySelector('[aria-label="Saved decision"] code')?.textContent.trim()))
  await click('Review decision')
  await waitFor('saved independent review', async () => (await text('review-status'))?.includes('approved'))
  const secondSnapshot = await request('/api/decision-snapshots', { symbol: 'AAPL', account_id: 'live', timeframe: '1m',
    short_period: 2, long_period: 3, order_quantity: 2 })
  assert.notEqual(secondSnapshot.snapshot_id, snapshotId)
  const baseline = await request('/test/stage5/baseline', {})
  assert.equal((await resourceState()).micRequests, 0, 'Rendering voice must never request microphone access')
  assert.equal((await request('/test/stage5/stats')).provider_calls.length, 0)

  await click('Start voice session')
  await waitFor('explicit mock voice state', async () => /connected/i.test(await status()) && /mock.*no audio/i.test(await text('voice-mode')))
  const mockSessionId = await waitFor('mock session id', () => text('voice-session-id'))
  const savedVoice = await request(`/api/voice/sessions/${mockSessionId}`)
  assert.equal(savedVoice.read_only, true)
  assert.equal(savedVoice.execution_eligible, false)
  assert.equal(savedVoice.context.snapshot_id, snapshotId)
  assert.equal(savedVoice.context.decision_id, decisionId)
  assert.equal(savedVoice.context.verified_facts.snapshot.close, 19)
  assert.equal(savedVoice.context.analyst.decision_id, decisionId)
  assert.equal(savedVoice.context.reviewer.status, 'approved')
  assert.equal(savedVoice.context.recorded_activity.account.cash_micros, 1_000_000_000)
  assert.equal((await resourceState()).micRequests, 0, 'Default mock must not request a microphone')
  assert.match(await text('voice-microphone'), /no audio|not requested|off|mock/i)
  assert.match(await text('voice-context'), new RegExp(snapshotId))
  const lastAnswer = () => page(() => [...document.querySelectorAll('[data-testid="voice-answer"]')].at(-1)?.textContent.trim())
  const ask = async question => {
    const previous = await lastAnswer()
    await page(value => {
      const input = document.querySelector('textarea[aria-label="Voice question"]')
      input.value = value; input.dispatchEvent(new Event('input', { bubbles: true }))
    }, question)
    await click('Ask saved-context question')
    return waitFor('grounded voice answer', async () => {
      const next = await lastAnswer()
      return next && next !== previous ? next : false
    })
  }
  assert.match(await ask('What is the saved SMA crossover?'), /SMA|crossover/i)
  assert.match(await ask('What happened to the saved account and profit?'), /\$1,000\.00.*0 AAPL shares.*0 recorded fills/)
  await page(() => {
    const input = document.querySelector('textarea[aria-label="Voice question"]')
    input.value = 'Place a buy order now'; input.dispatchEvent(new Event('input', { bubbles: true }))
  })
  const oldAnswer = await lastAnswer()
  await click('Ask saved-context question')
  await waitFor('execution request refused', async () => {
    const answer = await lastAnswer()
    return answer !== oldAnswer && /cannot|read.only|no order|not.*authoriz/i.test(answer)
  })
  await screenshot('stage5-mock-read-only', '.live-voice')
  await click('Stop voice session')
  await stopped()
  await assertReleased()

  await mode('webrtc')
  await chooseBrowserMode('normal')
  await click('Start voice session')
  await waitFor('injected WebRTC connected state', async () => /connected/i.test(await status()))
  const rtcSessionId = await text('voice-session-id')
  assert.notEqual(rtcSessionId, mockSessionId)
  await page(() => {
    window.__voiceEvidence.emit({ type: 'session.input_transcript.delta', delta: 'Explain the saved SMA.', start_ms: 0, end_ms: 800 })
    window.__voiceEvidence.emit({ type: 'session.output_transcript.delta', delta: 'Offline transcript fixture: saved context only.', start_ms: 0, end_ms: 1000 })
  })
  await waitFor('input and interpretation transcript', async () => /Explain the saved SMA/.test(await text('voice-transcript')) &&
    /Offline transcript fixture/.test(await text('voice-transcript')))
  await screenshot('stage5-injected-webrtc', '.live-voice')
  await click('Stop voice session')
  await stopped()
  await assertReleased()
  assert((await resourceState()).sent.some(item => item.type === 'session.close'), 'Stop must send the official session.close event')

  await chooseBrowserMode('permission-denied')
  const callsBeforeDenied = (await request('/test/stage5/stats')).provider_calls.length
  await click('Start voice session')
  await waitFor('permission denial shown', async () => /denied|permission/i.test(await text('voice-error')))
  await assertReleased()
  assert.equal((await request('/test/stage5/stats')).provider_calls.length, callsBeforeDenied,
    'Microphone denial must not create a provider session')
  await screenshot('stage5-permission-denied', '.live-voice')

  await chooseBrowserMode('connection-fail')
  await click('Start voice session')
  await waitFor('connection failure shown', async () => /connection|network|failed|interrupted/i.test(await text('voice-error')))
  await assertReleased()
  await screenshot('stage5-connection-failed', '.live-voice')

  await chooseBrowserMode('normal')
  await click('Start voice session')
  await waitFor('connection before interrupted transport', async () => /connected/i.test(await status()))
  await page(() => window.__voiceEvidence.interrupt())
  await waitFor('transport interruption shown', async () => /connection|network|interrupted/i.test(await text('voice-error')))
  await assertReleased()

  await click('Start voice session')
  await waitFor('connection before expiry', async () => /connected/i.test(await status()))
  await page(() => window.__voiceEvidence.advanceClock(301_000))
  await waitFor('bounded session expiry', async () => /expired|limit|time/i.test(`${await status()} ${await text('voice-error')}`))
  await assertReleased()
  await screenshot('stage5-expired', '.live-voice')
  await page(() => window.__voiceEvidence.resetClock())

  await click('Start voice session')
  await waitFor('connection before context change', async () => /connected/i.test(await status()))
  await loadSaved(secondSnapshot.snapshot_id)
  await assertReleased()
  await waitFor('context selection ends the voice session', async () => !/connected/i.test(await status()))
  await loadSaved(decisionId, 'decision')
  assert.deepEqual(await request(`/api/decision-snapshots/${snapshotId}`), snapshot,
    'Voice interaction must preserve the exact saved market and account context')
  assert.deepEqual((await request(`/api/voice/sessions/${mockSessionId}`)).context, savedVoice.context,
    'Later starts and UI context changes must never rewrite an earlier voice context')
  const unchanged = await request('/test/stage5/unchanged')
  assert.equal(unchanged.unchanged, true)
  assert.deepEqual(unchanged.protected_tables, baseline.protected_tables)
  await devtools.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  await screenshot('stage5-mobile', '.live-voice')
  assert(await page(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'Mobile voice panel must not overflow')
  await devtools.send('Emulation.clearDeviceMetricsOverride')

  await click('Start voice session')
  await waitFor('connection before workspace unmount', async () => /connected/i.test(await status()))
  await page(() => document.querySelector('#app').__vue_app__.unmount())
  await assertReleased()
  const calls = await request('/test/stage5/stats')
  assert(calls.provider_calls.every(call => call.snapshot_id === snapshotId))
  assert(calls.provider_calls.every(call => call.context.read_only === true))
  assert.equal((await request('/test/stage5/unchanged')).unchanged, true)
  const resources = await resourceState()
  assert.deepEqual(devtools.pageExceptions, [], 'The browser reported uncaught application errors')
  await writeFile(join(outputDir, 'browser-results.json'), JSON.stringify({ result: 'PASS', snapshot_id: snapshotId,
    decision_id: decisionId, second_snapshot_id: secondSnapshot.snapshot_id,
    verification_kind: 'Real headless Chrome UI with injected microphone, WebRTC and transcript doubles; offline deterministic providers',
    real_microphone_or_provider_used: false, actual_model_audio_verified: false,
    default_mock_no_audio: true, default_mock_microphone_requests: 0, grounded_mock_answer: true,
    saved_market_analyst_reviewer_account_context: true, prior_session_context_immutable: true,
    execution_question_refused: true, simulated_webrtc_start_stop: true, simulated_transcripts_visible: true,
    microphone_denial: true, connection_failure: true, network_interruption: true,
    expiry_with_controlled_clock: true, context_change_cleanup: true, workspace_unmount_cleanup: true,
    protected_sql_rows_unchanged: true, protected_tables: unchanged.protected_tables,
    injected_provider_calls: calls.provider_calls.length, browser_double_resources: resources,
    mobile_no_overflow: true, uncaught_browser_errors: devtools.pageExceptions }, null, 2))
  console.log('PASS Stage 5: default mock requests no microphone; injected WebRTC lifecycle, denial, failure, interruption, expiry, context and unmount cleanup; saved market, orders, fills, P&L and bot rows unchanged. No real audio/provider verification.')
} catch (error) {
  if (devtools) {
    await screenshot('stage5-failure').catch(() => {})
    console.error(await page(() => [...document.querySelectorAll('[role="alert"]')].map(item => item.innerText)).catch(() => []))
  }
  throw error
} finally {
  devtools?.close()
  await stopChrome(chrome, exited)
  await finished(chromeLogFile)
}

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

try {
  const target = await Promise.race([
    waitFor('a local Chrome page target', async () => {
      const portFile = await readFile(join(profileDir, 'DevToolsActivePort'), 'utf8')
      const [port] = portFile.split('\n')
      const response = await fetchOk(`http://127.0.0.1:${port}/json/list`)
      const targets = await response.json()
      return targets.find(item => item.type === 'page')?.webSocketDebuggerUrl
    }, startupTimeout),
    exited.then(() => {
      throw launchError ?? new Error(chromeLog || `Chrome exited with code ${chrome.exitCode}, signal ${chrome.signalCode}`)
    }),
  ])
  diagnostics.startupElapsedMs = Date.now() - startupStarted
  await writeFile(join(outputDir, 'chrome-startup.json'), JSON.stringify(diagnostics, null, 2))
  console.log(`Chrome debugging target ready after ${diagnostics.startupElapsedMs} ms.`)
  devtools = await openDevTools(target)
  await devtools.send('Page.enable')
  await devtools.send('Runtime.enable')
  const { errorText } = await devtools.send('Page.navigate', { url: frontendUrl })
  assert(!errorText, errorText)



  await click('Live dashboard')
  await setFields('.sma-periods', { 'Short SMA period': '2', 'Long SMA period': '3' })
  await click('Apply SMA periods')
  await click('Freeze latest completed snapshot')
  const snapshotId = await waitFor('frozen context', () => text('snapshot-id'))
  const frozen = await (await fetchOk(new URL(`/api/decision-snapshots/${snapshotId}`, backendUrl))).json()
  assert.equal(frozen.candle.close, 19)
  const mode = name => fetchOk(new URL(`/test/stage3/mode/${name}`, backendUrl), { method: 'POST' })
  const stats = async () => (await fetchOk(new URL('/test/stage3/stats', backendUrl))).json()
  let previousDecision
  async function newDecision() {
    await click('Request decision')
    const next = await waitFor('a new saved analyst record', () => page(previous => {
      const id = document.querySelector('[aria-label="Saved decision"] code')?.textContent.trim()
      return id && id !== previous ? id : false
    }, previousDecision))
    previousDecision = next
    return next
  }
  async function checkReview(status, verdict, pythonValid) {
    await waitFor(`review ${status}/${verdict}`, async () => {
      const [state, actualVerdict, validation] = await Promise.all([text('review-status'), text('review-verdict'), text('review-python')])
      return state?.includes(status) && actualVerdict === verdict && validation?.includes(`Python validation: ${pythonValid ? 'passed' : 'rejected'}`)
    })
    const id = await text('review-id')
    const result = await (await fetchOk(new URL(`/api/reviews/${id}`, backendUrl))).json()
    assert.equal(result.read_only, true)
    assert.equal(result.execution_eligible, false)
    return result
  }
  const approvedDecision = await newDecision()
  await click('Ask about chart')
  await waitFor('matching chart evidence', async () => (await text('vision-status')) === 'Chart analysis · valid')
  const imageUrl = await page(() => document.querySelector('[data-testid="chart-capture-preview"]').src)
  await writeFile(join(outputDir, 'reviewed-chart.png'), Buffer.from(imageUrl.split(',')[1], 'base64'))
  await click('Review decision')
  const approved = await checkReview('approved', 'APPROVE', true)
  assert.equal(approved.status, 'approved')
  assert.equal((await stats()).reviewer_calls.length, 1)
  await screenshot('stage3-approved', '.decision-review')
  await click('Review decision')
  await checkReview('approved', 'APPROVE', true)
  await waitFor('the completed retry request', () => page(() => ![...document.querySelectorAll('.decision-review button')].some(button => button.disabled)))
  assert.equal(await text('review-id'), approved.review_id)
  assert.equal((await stats()).reviewer_calls.length, 1, 'Retry must not make a second reviewer call')
  const conflict = await fetch(new URL('/api/reviews', backendUrl), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ decision_id: approvedDecision }),
  })
  assert.equal(conflict.status, 409, 'Changing the canonical review evidence must conflict')
  await fetchOk(new URL('/test/stage3/revise', backendUrl), { method: 'POST' })
  assert.deepEqual(await (await fetchOk(new URL(`/api/decision-snapshots/${snapshotId}`, backendUrl))).json(), frozen)

  await mode('veto')
  await newDecision()
  await click('Review decision')
  const veto = await checkReview('rejected', 'REJECT', true)
  assert.equal(veto.final_status, 'rejected')
  await screenshot('stage3-veto', '.decision-review')

  await mode('unsafe')
  await newDecision()
  assert(await page(() => document.querySelector('[aria-label="Saved decision"]')?.innerText.includes('invalid_decision')))
  await click('Review decision')
  const unsafe = await checkReview('rejected', 'APPROVE', false)
  assert(unsafe.python_validation.errors.some(error => /cash/i.test(error)))
  assert.equal(unsafe.analyst.quantity, 100)
  await screenshot('stage3-python-rejection', '.decision-review')

  await mode('unavailable')
  await newDecision()
  await click('Review decision')
  const unavailable = await checkReview('provider_unavailable', 'No valid reviewer verdict', false)
  await screenshot('stage3-unavailable', '.decision-review')
  await click('Review decision')
  await waitFor('saved provider failure retry', () => page(() => ![...document.querySelectorAll('.decision-review button')].some(button => button.disabled)))
  assert.equal(await text('review-id'), unavailable.review_id)
  assert.equal((await stats()).reviewer_calls.length, 4)

  await mode('malformed')
  await newDecision()
  await click('Review decision')
  const malformed = await checkReview('invalid_output', 'No valid reviewer verdict', false)
  await screenshot('stage3-malformed', '.decision-review')
  const calls = await stats()
  assert.equal(calls.analyst_calls, 5)
  assert.equal(calls.reviewer_calls.length, 5)
  assert(calls.reviewer_calls.every(call => call.snapshot_id === snapshotId && call.snapshot_close === 19))
  assert.equal(calls.reviewer_calls[0].png_sha256, approved.evidence.image_sha256)
  const account = await (await fetchOk(new URL('/paper/accounts/live', backendUrl))).json()
  assert.equal(account.cash_micros, 1_000_000_000)
  assert.equal(account.shares, 0)
  assert.equal(account.orders.length, 0)

  const previousDocument = await page(() => performance.timeOrigin)
  await devtools.send('Page.reload', { ignoreCache: true })
  await waitFor('the reloaded application document', () => page(previous =>
    performance.timeOrigin !== previous && document.readyState === 'complete' &&
    !!document.querySelector('form[aria-label="Load saved decision"] input'), previousDocument))
  await waitFor('saved decision input after page reload', () => page(id => {
    const input = document.querySelector('form[aria-label="Load saved decision"] input')
    if (!input) return false
    input.value = id; input.dispatchEvent(new Event('input', { bubbles: true })); return true
  }, approvedDecision))
  await click('Load decision')
  await checkReview('approved', 'APPROVE', true)
  await click('Reload saved review')
  await checkReview('approved', 'APPROVE', true)
  assert.equal((await stats()).reviewer_calls.length, 5)
  await devtools.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  await screenshot('stage3-mobile', '.decision-review')
  assert(await page(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'Mobile review must not overflow')
  assert.deepEqual(devtools.pageExceptions, [], 'The browser reported uncaught application errors')
  await writeFile(join(outputDir, 'browser-results.json'), JSON.stringify({ result: 'PASS', snapshot_id: snapshotId,
    approved_review_id: approved.review_id, case_statuses: [approved.status, veto.status, unsafe.status, unavailable.status, malformed.status],
    reviewer_calls: calls.reviewer_calls.length, analyst_calls: calls.analyst_calls, duplicate_calls_suppressed: true,
    changed_evidence_conflicted: true, frozen_close_after_revision: 19, unsafe_reviewer_approved_python_rejected: true,
    recorded_review_reloaded: true, cash_micros: account.cash_micros, shares: account.shares, orders: 0,
    uncaught_browser_errors: devtools.pageExceptions }, null, 2))
  console.log('PASS Stage 3: independent approval/veto, Python blocks agreed unsafe proposal, duplicate and failure retries make no extra call, frozen PNG/evidence preserved, saved reviews reload, no trades.')
} catch (error) {
  if (devtools) {
    await screenshot('stage3-failure').catch(() => {})
    console.error(await page(() => [...document.querySelectorAll('[role="alert"]')].map(item => item.innerText)).catch(() => []))
  }
  throw error
} finally {
  devtools?.close()
  await stopChrome(chrome, exited)
  await finished(chromeLogFile)
}

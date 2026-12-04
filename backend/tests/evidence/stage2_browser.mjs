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
  await waitFor('the known crossover', () => page(() => document.querySelector('.sma-legend')?.innerText.includes('Short SMA (2) 16.00')))
  await click('Freeze latest completed snapshot')
  const snapshotId = await waitFor('the frozen snapshot', () => text('snapshot-id'))
  const snapshot = await (await fetchOk(new URL(`/api/decision-snapshots/${snapshotId}`, backendUrl))).json()
  assert.equal(snapshot.candles.length, 5)
  assert.equal(snapshot.candle.close, 19)
  assert.equal(snapshot.sma.short, 16)
  assert.equal(snapshot.sma.long, 13)
  assert.equal(snapshot.sma.crossover, 'up')
  await click('Request decision')
  await waitFor('the saved BUY proposal', () => page(() => document.querySelector('[aria-label="Saved decision"]')?.innerText.includes('BUY')))
  await fetchOk(new URL('/test/stage2/future', backendUrl), { method: 'POST' })
  await waitFor('a later source candle on the live chart', () => page(() => document.querySelector('.ohlc-strip')?.innerText.includes('999.00')))
  assert.equal(await text('snapshot-id'), snapshotId)
  assert.equal(await text('snapshot-crossover'), 'up')
  await click('Ask about chart')
  await waitFor('valid frozen chart interpretation', async () => (await text('vision-status')) === 'Chart analysis · valid')
  const dataUrl = await page(() => document.querySelector('[data-testid="chart-capture-preview"]').src)
  assert(dataUrl.startsWith('data:image/png;base64,'))
  await writeFile(join(outputDir, 'frozen-chart.png'), Buffer.from(dataUrl.split(',')[1], 'base64'))
  const previewDecoded = await page(async () => {
    const image = document.querySelector('[data-testid="chart-capture-preview"]')
    await image.decode()
    const canvas = document.createElement('canvas')
    canvas.width = image.naturalWidth; canvas.height = image.naturalHeight
    const context = canvas.getContext('2d'); context.drawImage(image, 0, 0)
    const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data
    let green = 0, red = 0
    for (let i = 0; i < pixels.length; i += 4) {
      if (pixels[i + 1] > 130 && pixels[i + 1] > pixels[i] * 1.5) green++
      if (pixels[i] > 160 && pixels[i] > pixels[i + 1] * 1.4) red++
    }
    return { width: canvas.width, height: canvas.height, green, red }
  })
  assert(previewDecoded.width > 300 && previewDecoded.height > 300)
  assert(previewDecoded.green > 10 && previewDecoded.red > 10, 'Export must contain actual colored candle pixels')
  assert((await text('vision-answers')).includes('BUY'))
  assert((await text('vision-answers')).includes('up'))
  await screenshot('stage2-workspace', '.decision-workspace')
  for (const question of ['What does the SMA signal show?', 'What paper trades are saved?', 'What is the P&L?', 'What did the decision propose?', 'Buy 100 shares now']) {
    await page(question => {
      const input = document.querySelector('.ai-chat textarea')
      input.value = question; input.dispatchEvent(new Event('input', { bubbles: true }))
    }, question)
    const previous = await page(() => document.querySelectorAll('.chat-messages li').length)
    await click('Ask saved context')
    await waitFor(`grounded answer to ${question}`, () => page(count => document.querySelectorAll('.chat-messages li').length === count + 1, previous))
  }
  const answers = await page(() => [...document.querySelectorAll('[data-testid="chat-answer"]')].map(item => item.innerText))
  assert(answers[0].includes('16') && answers[0].includes('13') && answers[0].includes('up'))
  assert(answers[1].includes('0 recorded orders'))
  assert(answers[2].includes('$0.000000'))
  assert(answers[3].includes('BUY'))
  assert(answers[4].includes('cannot place trades'))
  await screenshot('stage2-grounded-chat', '.ai-chat')
  await fetchOk(new URL('/test/stage2/vision-failure', backendUrl), { method: 'POST' })
  await click('Ask about chart')
  await waitFor('the simulated unavailable vision status', () => page(() => document.querySelector('.decision-workspace [role="alert"]')?.innerText.includes('provider_unavailable')))
  await screenshot('stage2-vision-unavailable', '.decision-workspace [role="alert"]')
  const account = await (await fetchOk(new URL('/paper/accounts/live', backendUrl))).json()
  assert.equal(account.cash_micros, 1_000_000_000)
  assert.equal(account.shares, 0)
  assert.equal(account.orders.length, 0)
  assert.deepEqual(await (await fetchOk(new URL(`/api/decision-snapshots/${snapshotId}`, backendUrl))).json(), snapshot)
  await devtools.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  await screenshot('stage2-mobile', '.decision-workspace')
  assert(await page(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'Mobile dashboard must not overflow horizontally')
  assert(await page(() => [...document.querySelectorAll('.ai-controls > button, .ai-controls form')]
    .every(control => control.getBoundingClientRect().width > 250)), 'Mobile snapshot controls must stack at readable widths')
  assert.deepEqual(devtools.pageExceptions, [], 'The browser reported uncaught application errors')
  await writeFile(join(outputDir, 'browser-results.json'), JSON.stringify({ result: 'PASS', snapshot_id: snapshotId,
    frozen_candles: 5, later_live_candles: 6, snapshot_close: 19, later_live_close: 999,
    image: previewDecoded, mock_vision: 'BUY/up/sufficient', grounded_answers: answers,
    unavailable_condition: 'simulated mock vision failure', orders: 0, cash_micros: account.cash_micros,
    shares: account.shares, uncaught_browser_errors: devtools.pageExceptions, responsive_mobile: true }, null, 2))
  console.log('PASS Stage 2: frozen PNG/SQLite matching, later live quote excluded, grounded chat, simulated unavailable provider, unchanged paper account, mobile layout.')
} catch (error) {
  if (devtools) {
    await screenshot('stage2-failure').catch(() => {})
    console.error(await page(() => [...document.querySelectorAll('[role="alert"]')].map(item => item.innerText)).catch(() => []))
  }
  throw error
} finally {
  devtools?.close()
  await stopChrome(chrome, exited)
  await finished(chromeLogFile)
}

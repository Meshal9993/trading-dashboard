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




  const state = async () => (await fetchOk(new URL('/api/bot/status?account_id=live', backendUrl))).json()
  const stats = async () => (await fetchOk(new URL('/test/stage4/stats', backendUrl))).json()
  const emit = name => fetchOk(new URL(`/test/stage4/event/${name}`, backendUrl), { method: 'POST' })
  const candle = minute => new Date(Date.UTC(2026, 10, 9, 15, minute)).toISOString().replace('.000Z', 'Z')
  async function stepAt(minute, expected) {
    return waitFor(`bot minute ${minute} ${expected}`, async () => {
      const step = (await state()).steps.find(item => item.candle_timestamp === candle(minute))
      return step?.state === expected ? step : false
    })
  }
  async function balances(cash, shares, realized, unrealized) {
    const expected = { 'bot-cash': cash, 'bot-shares': shares, 'bot-realized': realized, 'bot-unrealized': unrealized }
    await waitFor(`bot balances ${JSON.stringify(expected)}`, async () => {
      const actual = await Promise.all(Object.keys(expected).map(text))
      assert.deepEqual(actual, Object.values(expected))
      return true
    })
  }
  await click('Live dashboard')
  await setFields('.sma-periods', { 'Short SMA period': '1', 'Long SMA period': '2' })
  await click('Apply SMA periods')
  await waitFor('bot account loaded', async () => (await text('bot-cash')) === '$1,000.00')
  await setFields('.bot-controls', { 'Buy shares': '4', 'Sell shares': '1' })
  await click('Start simulated bot')
  await waitFor('running bot', async () => (await text('bot-status')) === 'Running')
  const firstRun = (await state()).run.id
  assert.equal((await state()).steps.length, 0, 'Start must not trade the historical warmup bars')
  await emit('up-signal')
  const buy = await stepAt(2, 'order_pending')
  assert.equal((await state()).account.orders[0].status, 'pending')
  await balances('$1,000.00', '0', '$0.00', '$0.00')
  const png = await waitFor('automatic chart PNG', () => page(() => document.querySelector('[data-testid="bot-capture-preview"]')?.src))
  await writeFile(join(outputDir, 'bot-upward-chart.png'), Buffer.from(png.split(',')[1], 'base64'))
  const callsBeforeRetry = await stats()
  await fetchOk(new URL(`/api/bot/steps/${buy.id}/analyze`, backendUrl), {
    method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ image_data_url: png }),
  })
  assert.deepEqual(await stats(), callsBeforeRetry, 'A duplicate analysis request must not repeat model calls')
  await screenshot('stage4-pending-buy', '.bot-panel')
  await emit('buy-fill')
  await stepAt(2, 'filled')
  await balances('$600.00', '4', '$0.00', '$0.00')
  await emit('value110')
  await stepAt(3, 'skipped')
  await balances('$600.00', '4', '$0.00', '$40.00')
  await emit('down-signal')
  await stepAt(4, 'order_pending')
  await emit('partial-fill')
  await stepAt(4, 'filled')
  await balances('$710.00', '3', '$10.00', '$30.00')
  await emit('value95')
  await stepAt(5, 'skipped')
  await balances('$710.00', '3', '$10.00', '-$15.00')
  await screenshot('stage4-partial-sale-pnl', '.bot-panel')
  await emit('recross-hold')
  const hold = await stepAt(6, 'skipped')
  assert.equal(hold.action, 'HOLD')
  assert.equal((await state()).account.orders.length, 2)
  await click('Stop simulated bot')
  await waitFor('stopped first run', async () => (await text('bot-status')) === 'Stopped')
  await page(() => {
    const checkbox = document.querySelector('.bot-controls input[type="checkbox"]')
    checkbox.checked = true; checkbox.dispatchEvent(new Event('change', { bubbles: true }))
  })
  await click('Start simulated bot')
  await waitFor('sell-all run', async () => { const current = await state(); return current.run.state === 'running' && current.run.id !== firstRun && current.run.config.sell_all })
  await emit('close-signal')
  const close = await stepAt(7, 'order_pending')
  assert.equal((await state()).account.orders[0].quantity, 3)
  await emit('close-fill')
  await stepAt(7, 'filled')
  await balances('$1,025.00', '0', '$25.00', '$0.00')
  const filled = (await state()).account.orders.filter(order => order.status === 'filled')
  assert.equal(filled.length, 3)
  assert.deepEqual(filled.map(order => [order.side, order.quantity, order.price_micros]), [['sell', 3, 105000000], ['sell', 1, 110000000], ['buy', 4, 100000000]])
  await screenshot('stage4-final-account', '.bot-panel')
  const visibleOrders = await table('Simulated account order history')
  assert(visibleOrders.includes('$100.00') && visibleOrders.includes('$110.00') && visibleOrders.includes('$105.00'), 'Visible order history must show all three observed fill prices')
  await screenshot('stage4-filled-orders', '.bot-panel > .table-scroll:last-child')
  await emit('veto-signal')
  const veto = await stepAt(8, 'skipped')
  assert.equal(veto.review.reviewer.response.verdict, 'REJECT')
  assert.equal((await state()).account.orders.length, 3)
  await screenshot('stage4-reviewer-veto', '.bot-panel')
  await emit('flat-down')
  await stepAt(9, 'skipped')
  await emit('pending-buy')
  const cancelled = await stepAt(10, 'order_pending')
  await click('Stop simulated bot')
  await waitFor('pending order cancelled', async () => (await state()).account.orders[0].status === 'rejected')
  await emit('after-stop-price')
  await stepAt(10, 'skipped')
  await balances('$1,025.00', '0', '$25.00', '$0.00')
  await screenshot('stage4-stop-pending-order', '.bot-panel')
  await click('Start simulated bot')
  await waitFor('third explicit run', async () => (await state()).run.state === 'running')
  await emit('flat-down-again')
  await stepAt(11, 'skipped')
  await emit('blocked-buy')
  await waitFor('a pending model reply', async () => (await stats()).blocked_analyst)
  assert(await page(() => [...document.querySelectorAll('.bot-controls button')].some(button => button.textContent.trim() === 'Stop simulated bot' && !button.disabled)), 'Stop must remain enabled while AI is pending')
  await click('Stop simulated bot')
  await waitFor('stop committed during model await', async () => (await state()).run.state === 'stopped')
  await fetchOk(new URL('/test/stage4/release-analyst', backendUrl), { method: 'POST' })
  await waitFor('model reply released', async () => !(await stats()).blocked_analyst)
  await emit('after-second-stop-price')
  const stopped = await state()
  await emit('stopped-candle')
  await delay(1200)
  const final = await state()
  assert.equal(final.steps.length, stopped.steps.length, 'Stopped bot must not evaluate another completed candle')
  assert.equal(final.account.orders.length, 4, 'Stopped late reply must not create a fifth order')
  assert.equal(final.account.orders.filter(order => order.status === 'filled').length, 3)
  assert.equal(final.account.cash_micros, 1025000000)
  assert.equal(final.account.shares, 0)
  assert.equal(final.account.pnl.current.realized_micros, 25000000)
  assert.equal(final.account.pnl.current.unrealized_micros, 0)
  const uniqueCandles = new Set(final.steps.map(step => [step.account_id, step.strategy, step.symbol, step.timeframe, step.candle_timestamp].join('|')))
  assert.equal(uniqueCandles.size, final.steps.length)
  await screenshot('stage4-stop-pending-model', '.bot-panel')
  await devtools.send('Emulation.setDeviceMetricsOverride', { width: 390, height: 844, deviceScaleFactor: 1, mobile: true })
  await screenshot('stage4-mobile', '.bot-panel')
  assert(await page(() => document.documentElement.scrollWidth <= window.innerWidth + 1), 'Bot mobile layout must not overflow')
  assert.deepEqual(devtools.pageExceptions, [], 'Uncaught browser application error')
  await writeFile(join(outputDir, 'browser-results.json'), JSON.stringify({ result: 'PASS',
    fills: filled.map(order => ({ side: order.side, quantity: order.quantity, price_micros: order.price_micros })),
    final_cash_micros: final.account.cash_micros, shares: final.account.shares,
    realized_micros: final.account.pnl.current.realized_micros, unrealized_micros: final.account.pnl.current.unrealized_micros,
    duplicate_model_calls_prevented: true, unique_candle_steps: uniqueCandles.size,
    veto_prevented_order: true, hold_prevented_order: true, pending_order_stopped: true,
    pending_model_stopped: true, stopped_candle_not_evaluated: true, orders: final.account.orders.length,
    cancelled_step_id: cancelled.id, close_step_id: close.id, mock_provider_stats: await stats(),
    uncaught_browser_errors: devtools.pageExceptions }, null, 2))
  console.log('PASS Stage 4: automatic frozen chart/vision/analyst/reviewer, three later-price fills yield $1025/$25, HOLD/veto skip, duplicate calls blocked, Stop cancels queued order and late model reply; no real trading.')
} catch (error) {
  if (devtools) {
    await screenshot('stage4-failure').catch(() => {})
    console.error(await page(() => [...document.querySelectorAll('[role="alert"]')].map(item => item.innerText)).catch(() => []))
  }
  throw error
} finally {
  devtools?.close()
  await stopChrome(chrome, exited)
  await finished(chromeLogFile)
}

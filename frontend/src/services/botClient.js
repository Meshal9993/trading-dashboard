// Simulated automation transport. No brokerage or manual order endpoint exists here.
import { validateSnapshot } from './aiClient'

const object = value => value && typeof value === 'object' && !Array.isArray(value)
const uuid = value => typeof value === 'string' && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(value)
const accountId = value => value === 'live' || uuid(value)
const snapshotId = value => typeof value === 'string' && /^ds_[a-f0-9]{64}$/.test(value)
const whole = (value, minimum = 0, maximum = Number.MAX_SAFE_INTEGER) => Number.isSafeInteger(value) && value >= minimum && value <= maximum
const time = value => typeof value === 'string' && Number.isFinite(Date.parse(value))
const states = new Set(['awaiting_image', 'analyzing', 'order_pending', 'filled', 'skipped', 'interrupted'])

export class BotRequestError extends Error {
  constructor(message, record = null) { super(message); this.name = 'BotRequestError'; this.record = record }
}

export function validBotSettings(value) {
  return object(value) && accountId(value.account_id) && value.symbol === 'AAPL' &&
    ['1m', '5m', '15m', '1h', '1d'].includes(value.timeframe) &&
    whole(value.short_period, 1, 2000) && whole(value.long_period, 1, 2000) && value.short_period < value.long_period &&
    whole(value.buy_quantity, 1, 1_000_000) && whole(value.sell_quantity, 1, 1_000_000) && typeof value.sell_all === 'boolean'
}

export function validateBotStatus(value, expectedAccount) {
  if (!object(value) || value.simulation_only !== true || !accountId(expectedAccount) ||
      !object(value.account) || value.account.account_id !== expectedAccount ||
      !whole(value.account.cash_micros) || !whole(value.account.shares) || !Array.isArray(value.account.orders) ||
      !object(value.account.pnl?.current) || !Array.isArray(value.steps) ||
      !['realized_micros', 'unrealized_micros', 'total_micros'].every(key =>
        value.account.pnl.current[key] === null || Number.isSafeInteger(value.account.pnl.current[key]))) {
    throw new BotRequestError('The bot response is not a valid simulated account state.')
  }
  if (value.run !== null && (!object(value.run) || !uuid(value.run.id) || value.run.account_id !== expectedAccount ||
      !['running', 'stopped'].includes(value.run.state) || !whole(value.run.generation, 1) ||
      !validBotSettings(value.run.config) || value.run.config.account_id !== expectedAccount)) {
    throw new BotRequestError('The bot run does not match the selected simulated account.')
  }
  for (const step of value.steps) {
    if (!object(step) || !uuid(step.id) || !uuid(step.run_id) || !states.has(step.state) ||
        !time(step.candle_timestamp) || !(step.snapshot_id === null || snapshotId(step.snapshot_id)) ||
        !['decision_id', 'review_id', 'vision_id'].every(key => step[key] == null || uuid(step[key])) ||
        !(step.order_id == null || whole(step.order_id, 1)) ||
        !(step.action == null || ['BUY', 'SELL', 'HOLD', 'buy', 'sell', 'hold'].includes(step.action)) ||
        !(step.reason == null || typeof step.reason === 'string')) {
      throw new BotRequestError('The bot returned an invalid or mismatched candle audit.')
    }
  }
  if (value.pending_step !== null) {
    const pending = value.pending_step
    if (!object(pending) || !uuid(pending.step_id) || !value.run || value.run.state !== 'running') {
      throw new BotRequestError('The pending capture does not belong to an active simulated run.')
    }
    const snapshot = validateSnapshot(pending.snapshot)
    const step = value.steps.find(item => item.id === pending.step_id)
    if (!step || step.run_id !== value.run.id || step.state !== 'awaiting_image' ||
        step.snapshot_id !== snapshot.snapshot_id || snapshot.account_id !== expectedAccount ||
        snapshot.timeframe !== value.run.config.timeframe || snapshot.candle.timestamp !== step.candle_timestamp ||
        snapshot.sma.short_period !== value.run.config.short_period || snapshot.sma.long_period !== value.run.config.long_period) {
      throw new BotRequestError('The chart capture does not match its frozen bot candle and settings.')
    }
  }
  return value
}

export function createBotClient({ fetch: fetcher = (...args) => globalThis.fetch(...args) } = {}) {
  async function request(path, data, signal) {
    const response = await fetcher(path, { method: data === undefined ? 'GET' : 'POST', signal,
      ...(data === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }) })
    let result
    try { result = await response.json() } catch { throw new BotRequestError('The bot service returned unreadable data.') }
    if (!response.ok) {
      const message = typeof result?.explanation === 'string' ? result.explanation
        : typeof result?.detail === 'string' ? result.detail
          : Array.isArray(result?.detail) ? result.detail.map(item => item.msg || 'Invalid bot request').join('; ')
            : 'The simulated bot request failed. Refresh its recorded state before retrying.'
      throw new BotRequestError(message, object(result) ? result : null)
    }
    if (!object(result)) throw new BotRequestError('The bot service returned an invalid response.')
    return result
  }
  const stepPath = id => { if (!uuid(id)) throw new BotRequestError('Select a valid bot candle.'); return `/api/bot/steps/${id}` }
  return {
    async status(id, signal) {
      if (!accountId(id)) throw new BotRequestError('Select an existing simulated account.')
      return validateBotStatus(await request(`/api/bot/status?account_id=${encodeURIComponent(id)}`, undefined, signal), id)
    },
    async start(settings, signal) {
      if (!validBotSettings(settings) || !uuid(settings.request_id)) throw new BotRequestError('Use valid SMA periods and whole-share quantities from 1 to 1,000,000.')
      return validateBotStatus(await request('/api/bot/start', settings, signal), settings.account_id)
    },
    async stop(id, expectedAccount, signal) {
      if (!uuid(id)) throw new BotRequestError('Select a valid bot run to stop.')
      return validateBotStatus(await request(`/api/bot/runs/${id}/stop`, {}, signal), expectedAccount)
    },
    async analyze(id, image, signal) {
      if (typeof image !== 'string' || !image.startsWith('data:image/png;base64,')) throw new BotRequestError('Capture the frozen chart as a PNG first.')
      return request(stepPath(id) + '/analyze', { image_data_url: image }, signal)
    },
    async captureFailure(id, reason = 'capture_unavailable', signal) {
      if (!['capture_unavailable', 'capture_failed', 'snapshot_mismatch'].includes(reason)) throw new BotRequestError('Unsupported capture failure reason.')
      return request(stepPath(id) + '/capture-failure', { reason }, signal)
    },
  }
}

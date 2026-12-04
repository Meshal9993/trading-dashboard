import { expect, it, vi } from 'vitest'
import { createBotClient, validateBotStatus } from '../src/services/botClient'
import { frozenSnapshot } from './chartCaptureFixtures'

const runId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7010'
const stepId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7011'
const settings = { request_id: '3dc2f8ac-70f0-46ad-bd0a-d420a3db7012', account_id: 'live', symbol: 'AAPL',
  timeframe: '1m', short_period: 2, long_period: 3, buy_quantity: 4, sell_quantity: 1, sell_all: false }
function status(active = false, pending = false) {
  const snapshot = { ...frozenSnapshot(), account_id: 'live', account: { cash_micros: 1_000_000_000, shares: 0 } }
  const run = { id: runId, account_id: 'live', state: 'running', generation: 1, config: { ...settings } }
  const step = { id: stepId, run_id: runId, snapshot_id: snapshot.snapshot_id, state: 'awaiting_image',
    candle_timestamp: snapshot.candle.timestamp, action: null, reason: null, decision_id: null, review_id: null, vision_id: null, order_id: null }
  return { simulation_only: true, run: active ? run : null, account: { account_id: 'live', cash_micros: 1_000_000_000, shares: 0,
    orders: [], pnl: { current: { realized_micros: 0, unrealized_micros: 0, total_micros: 0 } } },
  steps: pending ? [step] : [], pending_step: pending ? { step_id: stepId, snapshot } : null }
}
const response = (value, ok = true) => ({ ok, json: async () => value })

it('uses only same-origin bot routes with stable Start identity and no direct order transport', async () => {
  const fetch = vi.fn().mockResolvedValue(response(status(true)))
  const client = createBotClient({ fetch })
  const signal = new AbortController().signal
  await client.start(settings, signal)
  expect(fetch).toHaveBeenLastCalledWith('/api/bot/start', expect.objectContaining({ signal, method: 'POST', body: JSON.stringify(settings) }))
  await client.status('live')
  expect(fetch.mock.calls.at(-1)[0]).toBe('/api/bot/status?account_id=live')
  await client.stop(runId, 'live')
  expect(fetch.mock.calls.at(-1)[0]).toBe(`/api/bot/runs/${runId}/stop`)
  expect(client.submitOrder).toBeUndefined()
  expect(fetch.mock.calls.every(([url]) => url.startsWith('/api/bot/'))).toBe(true)
})

it.each([
  value => { value.simulation_only = false },
  value => { value.account.account_id = runId },
  value => { value.account.cash_micros = '1000' },
  value => { value.account.shares = 0.5 },
  value => { value.account.pnl.current.unrealized_micros = 'unknown' },
  value => { value.run.state = 'broker-connected' },
  value => { value.run.config.symbol = 'MSFT' },
  value => { value.run.config.buy_quantity = true },
])('rejects unsafe or wrong-account status data', mutate => {
  const value = status(true)
  mutate(value)
  expect(() => validateBotStatus(value, 'live')).toThrow()
})

it('requires the pending snapshot to match its run, step, timeframe and completed cutoff', () => {
  expect(validateBotStatus(status(true, true), 'live').pending_step.step_id).toBe(stepId)
  for (const mutate of [
    value => { value.pending_step.snapshot.account_id = runId },
    value => { value.steps[0].snapshot_id = 'ds_' + 'b'.repeat(64) },
    value => { value.pending_step.snapshot.metadata[0].is_complete = false },
    value => { value.pending_step.snapshot.sma.short_period = 1 },
    value => { value.steps[0].state = 'filled' },
  ]) {
    const value = status(true, true); mutate(value)
    expect(() => validateBotStatus(value, 'live')).toThrow()
  }
})

it('sends only the exact chart PNG and a bounded capture-failure code', async () => {
  const fetch = vi.fn().mockResolvedValue(response({ state: 'skipped' }))
  const api = createBotClient({ fetch })
  await api.analyze(stepId, 'data:image/png;base64,frozen-pixels')
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ image_data_url: 'data:image/png;base64,frozen-pixels' })
  await api.captureFailure(stepId)
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ reason: 'capture_unavailable' })
  await expect(api.captureFailure(stepId, 'arbitrary provider error')).rejects.toThrow()
})

it('rejects invalid IDs, quantities and non-PNG input before fetching', async () => {
  const fetch = vi.fn()
  const api = createBotClient({ fetch })
  await expect(api.start({ ...settings, buy_quantity: 0 })).rejects.toThrow('whole-share')
  await expect(api.start({ ...settings, request_id: 'unsafe' })).rejects.toThrow()
  await expect(api.status('../orders')).rejects.toThrow()
  await expect(api.stop('../orders', 'live')).rejects.toThrow()
  await expect(api.analyze(stepId, 'data:image/jpeg;base64,wrong')).rejects.toThrow()
  await expect(api.captureFailure('../orders')).rejects.toThrow()
  expect(fetch).not.toHaveBeenCalled()
})

it('preserves explicit backend failures and rejects unreadable responses', async () => {
  const rejected = { explanation: 'Stop generation changed', state: 'skipped' }
  const api = createBotClient({ fetch: vi.fn().mockResolvedValue(response(rejected, false)) })
  await expect(api.analyze(stepId, 'data:image/png;base64,pixels')).rejects.toMatchObject({ message: rejected.explanation, record: rejected })
  const broken = createBotClient({ fetch: vi.fn().mockResolvedValue({ ok: true, json: async () => { throw new Error() } }) })
  await expect(broken.status('live')).rejects.toThrow('unreadable')
})

import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import BotPanel from '../src/components/BotPanel.vue'
import { frozenSnapshot } from './chartCaptureFixtures'

const client = vi.hoisted(() => ({ status: vi.fn(), start: vi.fn(), stop: vi.fn(), analyze: vi.fn(), captureFailure: vi.fn() }))
vi.mock('../src/services/botClient', async original => ({ ...await original(), createBotClient: () => client }))
const captureSnapshot = vi.fn()
const MarketChart = defineComponent({ name: 'MarketChart', props: ['mode', 'observations', 'sma', 'timeframe'],
  setup(_, { expose }) { expose({ captureSnapshot }); return () => null } })
const runId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7010'
const stepId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7011'
const nextStepId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7013'
function state(active = false, pending = false) {
  const snapshot = { ...frozenSnapshot(), account_id: 'live', account: { cash_micros: 1_000_000_000, shares: 0 } }
  const run = { id: runId, account_id: 'live', state: active ? 'running' : 'stopped', generation: 1,
    config: { account_id: 'live', symbol: 'AAPL', timeframe: '1m', short_period: 2, long_period: 3, buy_quantity: 4, sell_quantity: 1, sell_all: false } }
  const step = { id: stepId, run_id: runId, snapshot_id: snapshot.snapshot_id, state: 'awaiting_image',
    candle_timestamp: snapshot.candle.timestamp, created_at: snapshot.as_of, updated_at: snapshot.as_of, action: null, reason: null,
    decision_id: null, review_id: null, vision_id: null, order_id: null }
  return { simulation_only: true, run, account: { account_id: 'live', cash_micros: 1_000_000_000, shares: 0,
    orders: [], pnl: { current: { realized_micros: 0, unrealized_micros: 0, total_micros: 0 } } },
  steps: pending ? [step] : [], pending_step: pending ? { step_id: stepId, snapshot } : null }
}
let wrapper, current
beforeEach(() => {
  vi.useFakeTimers()
  current = { ...state(), run: null }
  client.status.mockImplementation(async () => structuredClone(current))
  client.start.mockImplementation(async () => { current = state(true); return structuredClone(current) })
  client.stop.mockImplementation(async () => { current = state(false); return structuredClone(current) })
  client.analyze.mockResolvedValue({ state: 'order_pending' })
  client.captureFailure.mockResolvedValue({ state: 'skipped' })
  captureSnapshot.mockResolvedValue('data:image/png;base64,actual-frozen-chart')
})
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.useRealTimers(); vi.clearAllMocks(); captureSnapshot.mockReset() })
async function render(props = {}) {
  wrapper = mount(BotPanel, { props: { accountId: 'live', timeframe: '1m', smaPeriods: { short: 2, long: 3 }, ...props }, global: { stubs: { MarketChart } } })
  await flushPromises(); return wrapper
}
async function click(label) {
  const button = wrapper.findAll('button').find(item => item.text() === label)
  if (button.attributes('type') === 'submit') await wrapper.get('.bot-controls').trigger('submit')
  else await button.trigger('click')
  await flushPromises()
}

it('loads recorded state without starting and submits the selected simulated sizing only on Start', async () => {
  await render()
  expect(client.start).not.toHaveBeenCalled()
  expect(wrapper.get('[data-testid=bot-status]').text()).toBe('Not started')
  const inputs = wrapper.findAll('input[type=number]')
  await inputs[0].setValue(4); await inputs[1].setValue(1)
  await click('Start simulated bot')
  expect(client.start).toHaveBeenCalledWith(expect.objectContaining({ account_id: 'live', symbol: 'AAPL',
    timeframe: '1m', short_period: 2, long_period: 3, buy_quantity: 4, sell_quantity: 1, sell_all: false,
    request_id: expect.stringMatching(/^[a-f0-9-]{36}$/i) }), expect.any(AbortSignal))
  expect(wrapper.get('[data-testid=bot-status]').text()).toBe('Running')
})

it('retains the same Start request ID after an uncertain network result', async () => {
  client.start.mockRejectedValueOnce(new Error('Connection interrupted'))
  await render(); await click('Start simulated bot')
  const first = client.start.mock.calls[0][0]
  expect(wrapper.get('[role=alert]').text()).toContain('same Start request ID')
  await click('Retry Start request')
  expect(client.start.mock.calls[1][0]).toEqual(first)
})

it('validates quantities before enabling any automation request', async () => {
  await render(); await wrapper.find('input[type=number]').setValue(0)
  await click('Start simulated bot')
  expect(client.start).not.toHaveBeenCalled()
  expect(wrapper.get('[role=alert]').text()).toContain('whole-share quantities')
})

it('captures exactly the frozen backend candle once despite duplicate polling responses', async () => {
  current = state(true, true)
  await render()
  expect(captureSnapshot).toHaveBeenCalledTimes(1)
  expect(captureSnapshot).toHaveBeenCalledWith(current.pending_step.snapshot)
  const chart = wrapper.findComponent(MarketChart)
  expect(chart.props('mode')).toBe('snapshot')
  expect(chart.props('observations')[0]).toMatchObject({ close: 19, event_time: current.pending_step.snapshot.candle.timestamp, is_complete: true })
  expect(client.analyze).toHaveBeenCalledWith(stepId, 'data:image/png;base64,actual-frozen-chart', expect.any(AbortSignal))
  expect(wrapper.get('[data-testid=bot-capture-preview]').attributes('src')).toBe('data:image/png;base64,actual-frozen-chart')
  await vi.advanceTimersByTimeAsync(3000); await flushPromises()
  expect(captureSnapshot).toHaveBeenCalledTimes(1)
  expect(client.analyze).toHaveBeenCalledTimes(1)
  expect(Object.isFrozen(captureSnapshot.mock.calls[0][0])).toBe(true)
})

it('keeps Stop enabled during a pending model request and ignores its late reply', async () => {
  let reply
  client.analyze.mockImplementation(() => new Promise(resolve => { reply = resolve }))
  current = state(true, true)
  await render()
  const stop = wrapper.findAll('button').find(item => item.text() === 'Stop simulated bot')
  expect(stop.element.disabled).toBe(false)
  const signal = client.analyze.mock.calls[0][2]
  await click('Stop simulated bot')
  expect(signal.aborted).toBe(true)
  expect(client.stop).toHaveBeenCalledWith(runId, 'live', expect.any(AbortSignal))
  expect(wrapper.get('[data-testid=bot-status]').text()).toBe('Stopped')
  reply({ state: 'order_pending' }); await flushPromises()
  expect(wrapper.get('[data-testid=bot-status]').text()).toBe('Stopped')
  expect(client.start).not.toHaveBeenCalled()
})

it('does not submit a PNG that finishes rendering after Stop', async () => {
  let finish
  captureSnapshot.mockImplementation(() => new Promise(resolve => { finish = resolve }))
  current = state(true, true)
  await render(); await click('Stop simulated bot')
  finish('data:image/png;base64,late-capture'); await flushPromises()
  expect(client.analyze).not.toHaveBeenCalled()
})

it('cannot resume from a late Start response after the known run has been stopped', async () => {
  let finishStart
  client.start.mockImplementation(() => { current = state(true); return new Promise(resolve => { finishStart = resolve }) })
  await render(); await click('Start simulated bot')
  await vi.advanceTimersByTimeAsync(1000); await flushPromises()
  expect(wrapper.get('[data-testid=bot-status]').text()).toBe('Running')
  await click('Stop simulated bot')
  finishStart(state(true, true)); await flushPromises()
  expect(wrapper.get('[data-testid=bot-status]').text()).toBe('Stopped')
  expect(captureSnapshot).not.toHaveBeenCalled()
  expect(client.analyze).not.toHaveBeenCalled()
})

it('latches local Stop intent when its response is unavailable and does not capture another candle', async () => {
  client.stop.mockRejectedValue(new Error('Stop unavailable'))
  current = state(true)
  await render(); await click('Stop simulated bot')
  expect(wrapper.get('[role=alert]').text()).toContain('Stop status is uncertain')
  current = state(true, true); current.pending_step.step_id = nextStepId; current.steps[0].id = nextStepId
  await vi.advanceTimersByTimeAsync(1000); await flushPromises()
  expect(captureSnapshot).not.toHaveBeenCalled()
  expect(wrapper.findAll('button').find(item => item.text() === 'Stop simulated bot').element.disabled).toBe(false)
})

it('records capture failure and skips analysis when frozen chart export is unavailable', async () => {
  captureSnapshot.mockRejectedValue(new Error('Future data mismatch'))
  current = state(true, true)
  await render()
  expect(client.analyze).not.toHaveBeenCalled()
  expect(client.captureFailure).toHaveBeenCalledWith(stepId, 'capture_unavailable', expect.any(AbortSignal))
  expect(wrapper.get('[role=alert]').text()).toContain('skipped without an order')
})

it('shows unavailable analysis and refreshes its recorded status without retrying model work', async () => {
  client.analyze.mockRejectedValue(new Error('Vision provider unavailable'))
  current = state(true, true)
  await render()
  expect(wrapper.get('[role=alert]').text()).toContain('Vision provider unavailable')
  await vi.advanceTimersByTimeAsync(2000); await flushPromises()
  expect(client.analyze).toHaveBeenCalledTimes(1)
})

it('keeps active settings explicit when the main dashboard timeframe changes', async () => {
  current = state(true)
  await render(); await wrapper.setProps({ timeframe: '5m' })
  expect(wrapper.text()).toContain('Stop before starting with the new dashboard settings')
  expect(client.start).not.toHaveBeenCalled()
})

it('shows persistent cash, holdings, realized/unrealized P&L and linked simulated fills', async () => {
  current = state(false, false)
  current.account.cash_micros = 1_025_000_000
  current.account.pnl.current.realized_micros = 25_000_000
  current.account.orders = [{ id: 1, side: 'sell', quantity: 3, status: 'filled', price_micros: 105_000_000 }]
  current.steps = [{ id: stepId, run_id: runId, state: 'filled', candle_timestamp: '2026-11-09T15:04:00Z', updated_at: '2026-11-09T15:05:10Z',
    action: 'SELL', order_id: 1, reason: 'Filled at next eligible quote', decision_id: 'saved-decision', review_id: 'saved-review',
    decision: { provider_explanation: 'Offline crossover proposal' }, review: { reviewer: { response: { verdict: 'APPROVE' }, explanation: 'Reviewed frozen facts' }, python_validation: { valid: true, errors: [] } } }]
  await render()
  expect(wrapper.get('[data-testid=bot-cash]').text()).toBe('$1,025.00')
  expect(wrapper.get('[data-testid=bot-shares]').text()).toBe('0')
  expect(wrapper.get('[data-testid=bot-realized]').text()).toBe('$25.00')
  expect(wrapper.get('[data-testid=bot-unrealized]').text()).toBe('$0.00')
  expect(wrapper.get('[data-testid=bot-step-state]').text()).toBe('filled')
  expect(wrapper.get('[aria-label="Latest automated decision"]').text()).toContain('saved-review')
  expect(wrapper.text()).toContain('$105.00')
})

it('does not poll, start or capture without a selected paper account', async () => {
  await render({ accountId: null })
  expect(client.status).not.toHaveBeenCalled()
  expect(client.start).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('Enable a separate paper replay account')
})

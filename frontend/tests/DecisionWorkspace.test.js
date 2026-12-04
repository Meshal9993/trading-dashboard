import { flushPromises, mount } from '@vue/test-utils'
import { defineComponent } from 'vue'
import { afterEach, expect, it, vi } from 'vitest'
import DecisionWorkspace from '../src/components/DecisionWorkspace.vue'

const captureSnapshot = vi.fn()
const MarketChart = defineComponent({
  name: 'MarketChart', props: ['mode', 'observations', 'sma', 'timeframe'],
  setup(props, { expose }) { expose({ captureSnapshot }); return () => null },
})
const id = 'ds_' + 'a'.repeat(64)
const otherId = 'ds_' + 'b'.repeat(64)
const time = '2026-11-09T15:04:00Z'
const frozen = (snapshotId = id) => ({
  snapshot_id: snapshotId, symbol: 'AAPL', timeframe: '1m', as_of: '2026-11-09T15:05:10Z',
  source: 'yahoo_finance_websocket', account_id: 'live', arrival_sequence: 5,
  account: { cash_micros: 1_000_000_000, shares: 0 },
  sma: { short_period: 2, long_period: 3, short: 16, long: 13, crossover: 'up' },
  candle: { timestamp: time, open: 19, high: 19, low: 19, close: 19, volume: null },
  candles: [{ timestamp: time, open: 19, high: 19, low: 19, close: 19, volume: null }],
  metadata: [{ timestamp: time, interval_end: '2026-11-09T15:05:00Z', is_complete: true }],
  sma_points: [{ timestamp: time, short: 16, long: 13, crossover: 'up' }],
})
const response = (value, ok = true) => ({ ok, json: async () => value })
const base = { snapshot_id: id, status: 'valid', provider: 'mock', model: 'offline', read_only: true, execution_eligible: false }
const decision = { ...base, decision_id: '3dc2f8ac-70f0-46ad-bd0a-d420a3db7001', action: 'BUY', quantity: 1,
  explanation: 'Recorded SMA 16/13 with upward crossover.', provider_explanation: 'Mock BUY interpretation.' }
const vision = { ...base, analysis_id: 'vision-1', answers: { action: 'BUY', crossover: 'up', evidence: 'sufficient' },
  interpretation: 'Mock vision interpretation.', verified_facts: { crossover: 'up' }, validation_errors: [] }
const chat = { ...base, message_id: 'chat-1', grounded_answer: 'The saved short SMA is 16 and long SMA is 13.',
  interpretation: 'Mock chat interpretation.', evidence_refs: ['sma'], verified_facts: { short: 16, long: 13 } }
let wrapper
afterEach(() => { wrapper?.unmount(); wrapper = null; captureSnapshot.mockReset(); vi.unstubAllGlobals() })
function setup(fetch, props = {}) {
  vi.stubGlobal('fetch', fetch)
  wrapper = mount(DecisionWorkspace, { props: { accountId: 'live', timeframe: '1m', smaPeriods: { short: 2, long: 3 }, ...props }, global: { stubs: { MarketChart } } })
  return wrapper
}
async function click(text) { await wrapper.findAll('button').find(button => button.text() === text).trigger('click'); await flushPromises() }
async function freeze() { await click('Freeze latest completed snapshot') }

it('freezes context independently and renders the actual chart component from saved data only', async () => {
  const fetch = vi.fn().mockResolvedValue(response(frozen()))
  setup(fetch)
  await freeze()
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ symbol: 'AAPL', account_id: 'live', timeframe: '1m', short_period: 2, long_period: 3, order_quantity: 1 })
  expect(wrapper.get('[data-testid=snapshot-id]').text()).toBe(id)
  expect(wrapper.get('[data-testid=snapshot-crossover]').text()).toBe('up')
  expect(wrapper.get('[aria-label="Verified snapshot facts"]').text()).toContain('$1,000.00')
  const chart = wrapper.findComponent(MarketChart)
  expect(chart.props('mode')).toBe('snapshot')
  expect(chart.props('observations')).toEqual([expect.objectContaining({ event_time: time, close: 19, is_complete: true })])
  expect(chart.props('sma').points).toEqual(frozen().sma_points)
  expect(fetch).toHaveBeenCalledTimes(1)
  await wrapper.setProps({ timeframe: '5m' })
  expect(chart.props('timeframe')).toBe('1m')
  expect(wrapper.text()).toContain('remain frozen')
})

it('shows a saved decision with provider interpretation separated from backend facts', async () => {
  setup(vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response(decision)))
  await freeze()
  await click('Request decision')
  const result = wrapper.get('[aria-label="Saved decision"]')
  expect(result.text()).toContain('Backend facts and validation: Recorded SMA 16/13')
  expect(result.text()).toContain('Model interpretation: Mock BUY')
  expect(result.text()).toContain('No order or execution authorization')
  expect(wrapper.find('.decision-review').exists()).toBe(true)
})

it('keeps an audited unaffordable analyst proposal visible for independent review while displaying Python rejection', async () => {
  const rejected = { ...decision, status: 'invalid_decision', quantity: 100,
    explanation: 'Insufficient simulated cash at the snapshot reference price.', validation_errors: ['Insufficient simulated cash'] }
  setup(vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response(rejected, false)))
  await freeze(); await click('Request decision')
  expect(wrapper.get('[aria-label="Saved decision"]').text()).toContain('invalid_decision')
  expect(wrapper.get('[role=alert]').text()).toContain('Insufficient simulated cash')
  expect(wrapper.find('.decision-review').exists()).toBe(true)
  expect(wrapper.findAll('button').find(button => button.text() === 'Review decision').element.disabled).toBe(false)
})

it('does not turn malformed rejected analyst output into a reviewable proposal', async () => {
  setup(vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response({ ...decision,
    status: 'invalid_decision', action: null, quantity: null }, false)))
  await freeze(); await click('Request decision')
  expect(wrapper.find('.decision-review').exists()).toBe(false)
})

it('captures the frozen chart and sends exactly those pixels with the same snapshot ID', async () => {
  const png = 'data:image/png;base64,unit-test-chart-pixels'
  captureSnapshot.mockResolvedValue(png)
  const fetch = vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response(vision))
  setup(fetch)
  await freeze()
  await click('Ask about chart')
  expect(captureSnapshot).toHaveBeenCalledWith(frozen())
  expect(JSON.parse(fetch.mock.calls[1][1].body)).toEqual({ snapshot_id: id, image_data_url: png })
  expect(wrapper.get('[data-testid=chart-capture-preview]').attributes('src')).toBe(png)
  expect(wrapper.get('figcaption').text()).toContain(frozen().as_of)
  expect(wrapper.get('[data-testid=vision-status]').text()).toContain('valid')
  expect(wrapper.get('[data-testid=vision-answers]').text()).toContain('BUY')
})

it('does not send an image when chart capture rejects a future-data mismatch', async () => {
  captureSnapshot.mockRejectedValue(new Error('Chart does not match the frozen snapshot.'))
  const fetch = vi.fn().mockResolvedValue(response(frozen()))
  setup(fetch)
  await freeze()
  await click('Ask about chart')
  expect(fetch).toHaveBeenCalledTimes(1)
  expect(wrapper.get('[role=alert]').text()).toContain('does not match')
  expect(wrapper.find('[data-testid=chart-capture-preview]').exists()).toBe(false)
})

it('grounds chat in the saved snapshot and links the selected decision and image analysis', async () => {
  captureSnapshot.mockResolvedValue('data:image/png;base64,pixels')
  const fetch = vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response(decision))
    .mockResolvedValueOnce(response(vision)).mockResolvedValueOnce(response(chat))
  setup(fetch)
  await freeze()
  await click('Request decision')
  await click('Ask about chart')
  await wrapper.get('textarea').setValue('What is the SMA signal?')
  await wrapper.get('[aria-label="Ask grounded chat"]').trigger('submit')
  await flushPromises()
  expect(JSON.parse(fetch.mock.calls[3][1].body)).toEqual({ snapshot_id: id, question: 'What is the SMA signal?', decision_id: decision.decision_id, vision_id: vision.analysis_id })
  expect(wrapper.get('[data-testid=chat-answer]').text()).toContain('saved short SMA is 16')
  expect(wrapper.text()).toContain('Model interpretation: Mock chat interpretation.')
  expect(fetch.mock.calls.every(([path]) => !path.includes('/orders'))).toBe(true)
})

it('shows provider failures and retains the selected saved context', async () => {
  setup(vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response({ status: 'provider_unavailable', explanation: 'Text provider is disabled.' }, false)))
  await freeze()
  await wrapper.get('textarea').setValue('What is the position?')
  await wrapper.get('[aria-label="Ask grounded chat"]').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[role=alert]').text()).toContain('Text provider is disabled.')
  expect(wrapper.get('[data-testid=snapshot-id]').text()).toBe(id)
})

it('loads existing decisions and their matching snapshots without another model call', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response(decision)).mockResolvedValueOnce(response(frozen()))
  setup(fetch)
  await wrapper.get('[aria-label="Load saved decision"] input').setValue(decision.decision_id)
  await wrapper.get('[aria-label="Load saved decision"]').trigger('submit')
  await flushPromises()
  expect(fetch.mock.calls.map(([path]) => path)).toEqual(['/api/decisions/' + decision.decision_id, '/api/decision-snapshots/' + id])
  expect(wrapper.get('[aria-label="Saved decision"]').text()).toContain('BUY')
})

it('clears old image, decisions and chat when selecting another saved snapshot', async () => {
  const fetch = vi.fn().mockResolvedValueOnce(response(frozen())).mockResolvedValueOnce(response(decision)).mockResolvedValueOnce(response(frozen(otherId)))
  setup(fetch)
  await freeze()
  await click('Request decision')
  await wrapper.get('[aria-label="Load saved snapshot"] input').setValue(otherId)
  await wrapper.get('[aria-label="Load saved snapshot"]').trigger('submit')
  await flushPromises()
  expect(wrapper.get('[data-testid=snapshot-id]').text()).toBe(otherId)
  expect(wrapper.find('[aria-label="Saved decision"]').exists()).toBe(false)
})

it('ignores an old request after settings change and aborts on unmount', async () => {
  let finish
  const fetch = vi.fn(() => new Promise(resolve => { finish = resolve }))
  setup(fetch)
  await wrapper.findAll('button').find(button => button.text() === 'Freeze latest completed snapshot').trigger('click')
  const signal = fetch.mock.calls[0][1].signal
  expect(signal.aborted).toBe(false)
  await wrapper.setProps({ timeframe: '5m' })
  expect(signal.aborted).toBe(true)
  finish(response(frozen()))
  await flushPromises()
  expect(wrapper.find('[data-testid=snapshot-id]').exists()).toBe(false)
})

it('disables capture before context exists and supports loading saved snapshots without a replay account', () => {
  setup(vi.fn(), { accountId: null })
  expect(wrapper.findAll('button').find(button => button.text() === 'Freeze latest completed snapshot').element.disabled).toBe(true)
  expect(wrapper.text()).toContain('Replay has no paper account yet')
  expect(wrapper.findAll('button').some(button => button.text() === 'Ask about chart')).toBe(false)
})

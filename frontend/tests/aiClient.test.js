import { expect, it, vi } from 'vitest'
import { createAiClient, validateSnapshot, validateReviewRecord, validateReviewableAnalyst } from '../src/services/aiClient'
import { analyst, decisionId, review, reviewId, snapshotId, visionId } from './reviewFixtures'

const id = 'ds_' + 'a'.repeat(64)
const time = '2026-11-09T15:04:00Z'
const frozen = () => ({
  snapshot_id: id, symbol: 'AAPL', timeframe: '1m', as_of: '2026-11-09T15:05:10Z', account: {},
  sma: { short_period: 2, long_period: 3, short: 16, long: 13, crossover: 'up' },
  candle: { timestamp: time, open: 19, high: 19, low: 19, close: 19, volume: null },
  candles: [{ timestamp: time, open: 19, high: 19, low: 19, close: 19, volume: null }],
  metadata: [{ timestamp: time, interval_end: '2026-11-09T15:05:00Z', is_complete: true }],
  sma_points: [{ timestamp: time, short: 16, long: 13, crossover: 'up' }],
})
const response = (value, ok = true) => ({ ok, json: async () => value })
const record = overrides => ({ snapshot_id: id, status: 'valid', read_only: true, execution_eligible: false, ...overrides })

it('creates and retrieves frozen context through same-origin read-only routes', async () => {
  const fetch = vi.fn().mockResolvedValue(response(frozen()))
  const api = createAiClient({ fetch })
  const signal = new AbortController().signal
  const settings = { symbol: 'AAPL', short_period: 2, long_period: 3 }
  expect(await api.createSnapshot(settings, signal)).toEqual(frozen())
  expect(fetch).toHaveBeenCalledWith('/api/decision-snapshots', expect.objectContaining({
    method: 'POST', signal, body: JSON.stringify(settings),
  }))
  expect(await api.getSnapshot(id)).toEqual(frozen())
  expect(fetch).toHaveBeenLastCalledWith('/api/decision-snapshots/' + id, expect.objectContaining({ method: 'GET' }))
})

it.each([
  value => { value.metadata[0].is_complete = false },
  value => { value.metadata[0].interval_end = '2026-11-09T15:06:00Z' },
  value => { value.candle.close = 999 },
  value => { value.sma_points[0].timestamp = '2026-11-09T15:03:00Z' },
  value => { value.candles[0].volume = -1 },
  value => { value.sma.short = 999 },
  value => { value.metadata[0].interval_end = value.candle.timestamp },
])('rejects unfinished, future, mismatched or invalid frozen chart data', change => {
  const value = frozen()
  change(value)
  expect(() => validateSnapshot(value)).toThrow()
})

it('blocks invalid IDs locally and rejects a snapshot response for another ID', async () => {
  const fetch = vi.fn().mockResolvedValue(response(frozen()))
  const api = createAiClient({ fetch })
  await expect(api.getSnapshot('../orders')).rejects.toThrow('valid saved snapshot ID')
  expect(fetch).not.toHaveBeenCalled()
  await expect(api.getSnapshot('ds_' + 'b'.repeat(64))).rejects.toThrow('mismatched')
})

it('preserves saved failure statuses without exposing an order control', async () => {
  const failure = { status: 'provider_unavailable', explanation: 'Vision provider is unavailable', validation_errors: [] }
  const api = createAiClient({ fetch: vi.fn().mockResolvedValue(response(failure, false)) })
  await expect(api.vision(id, 'data:image/png;base64,pixels')).rejects.toMatchObject({ message: failure.explanation, record: failure })
  expect(api.submitOrder).toBeUndefined()
})

it('rejects malformed JSON and unsafe or mismatched analysis results', async () => {
  const api = createAiClient({ fetch: vi.fn().mockResolvedValue({ ok: true, json: async () => { throw new Error() } }) })
  await expect(api.decide(id)).rejects.toThrow('unreadable')
  const unsafe = createAiClient({ fetch: vi.fn().mockResolvedValue(response(record({ decision_id: 'decision', execution_eligible: true }))) })
  await expect(unsafe.decide(id)).rejects.toThrow('read-only snapshot')
})

it('sends chart pixels and matching context and validates named vision answers', async () => {
  const vision = record({ analysis_id: 'vision', answers: { action: 'BUY', crossover: 'up', evidence: 'sufficient' }, interpretation: 'Mock image interpretation.' })
  const fetch = vi.fn().mockResolvedValueOnce(response(vision)).mockResolvedValueOnce(response({ ...vision, answers: { action: 'BUY' } }))
  const api = createAiClient({ fetch })
  expect(await api.vision(id, 'data:image/png;base64,pixels')).toEqual(vision)
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ snapshot_id: id, image_data_url: 'data:image/png;base64,pixels' })
  await expect(api.vision(id, 'data:image/png;base64,pixels')).rejects.toThrow('named answers')
})

it('links grounded chat to the selected decision and rejects missing evidence references', async () => {
  const chat = record({ message_id: 'chat', grounded_answer: 'Short SMA 16; long SMA 13.', interpretation: 'Offline interpretation.', evidence_refs: ['sma'] })
  const fetch = vi.fn().mockResolvedValueOnce(response(chat)).mockResolvedValueOnce(response({ ...chat, evidence_refs: null }))
  const api = createAiClient({ fetch })
  expect(await api.chat(id, 'What is the crossover?', { decision_id: 'selected' })).toEqual(chat)
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ snapshot_id: id, question: 'What is the crossover?', decision_id: 'selected' })
  await expect(api.chat(id, 'What is the crossover?')).rejects.toThrow('ungrounded')
})

it('requests and reloads the same read-only review through its decision identity', async () => {
  const fetch = vi.fn().mockResolvedValue(response(review({ vision_id: visionId })))
  const api = createAiClient({ fetch })
  await expect(api.review(decisionId, snapshotId, visionId)).resolves.toMatchObject({ review_id: reviewId })
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ decision_id: decisionId, vision_id: visionId })
  await expect(api.getReviewForDecision(decisionId, snapshotId)).resolves.toMatchObject({ review_id: reviewId })
  expect(fetch.mock.calls[1][0]).toBe(`/api/decisions/${decisionId}/review`)
  await expect(api.getReview(reviewId, decisionId, snapshotId)).resolves.toMatchObject({ review_id: reviewId })
  expect(fetch.mock.calls[2][0]).toBe(`/api/reviews/${reviewId}`)
})

it.each([
  value => { value.snapshot_id = 'ds_' + 'b'.repeat(64) },
  value => { value.decision_id = reviewId },
  value => { value.execution_eligible = true },
  value => { value.python_validation.valid = false },
  value => { value.python_validation.valid = 'true' },
  value => { value.python_validation.errors = ['Insufficient cash'] },
  value => { value.reviewer.response.verdict = 'REJECT' },
  value => { value.reviewer.response.reason_code = 'unsupported_signal' },
  value => { value.analyst.status = 'invalid_decision' },
  value => { value.reviewer.response.quantity = 999 },
  value => { value.analyst.snapshot_id = 'ds_' + 'b'.repeat(64) },
  value => { value.completed_at = null },
])('rejects mismatched, malformed or contradictory review outcomes', mutate => {
  const value = review()
  mutate(value)
  expect(() => validateReviewRecord(value, decisionId, snapshotId)).toThrow('malformed, contradictory')
})

it('validates complete review audit records even when an HTTP failure carries them', async () => {
  const failed = review({ status: 'provider_timeout', final_status: 'rejected', explanation: 'Reviewer timed out.',
    reviewer: { provider: 'mock-reviewer', model: 'offline', response: null, explanation: 'No reply.' } })
  const api = createAiClient({ fetch: vi.fn().mockResolvedValue(response(failed, false)) })
  await expect(api.review(decisionId, snapshotId)).rejects.toMatchObject({ record: failed })
  const forged = createAiClient({ fetch: vi.fn().mockResolvedValue(response({ ...failed, snapshot_id: 'ds_' + 'b'.repeat(64) }, false)) })
  await expect(forged.review(decisionId, snapshotId)).rejects.toMatchObject({ record: null })
})

it('blocks unsafe review identifiers before fetching and requires the requested chart evidence', async () => {
  const fetch = vi.fn().mockResolvedValue(response(review()))
  const api = createAiClient({ fetch })
  await expect(api.review('../orders', snapshotId)).rejects.toThrow('valid saved decision')
  await expect(api.getReviewForDecision(decisionId, 'bad')).rejects.toThrow('valid saved decision')
  await expect(api.getReview('../orders', decisionId, snapshotId)).rejects.toThrow('valid saved review ID')
  expect(fetch).not.toHaveBeenCalled()
  await expect(api.review(decisionId, snapshotId, visionId)).rejects.toThrow('malformed, contradictory')
})

it('admits audited Python-rejected proposals for review without admitting malformed analyst outputs', () => {
  expect(validateReviewableAnalyst(analyst({ status: 'invalid_decision', quantity: 100 }), snapshotId).quantity).toBe(100)
  for (const value of [analyst({ action: null }), analyst({ quantity: '100' }), analyst({ status: 'invalid_output' }),
    analyst({ execution_eligible: true }), analyst({ snapshot_id: 'ds_' + 'b'.repeat(64) })]) {
    expect(() => validateReviewableAnalyst(value, snapshotId)).toThrow('supported, matching')
  }
})

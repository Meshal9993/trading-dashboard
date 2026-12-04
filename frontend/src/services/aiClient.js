// Same-origin, read-only analysis calls. This client has no order endpoint.
export class AiRequestError extends Error {
  constructor(message, record = null) {
    super(message)
    this.name = 'AiRequestError'
    this.record = record
  }
}

const object = value => value && typeof value === 'object' && !Array.isArray(value)
const snapshotId = value => typeof value === 'string' && /^ds_[a-f0-9]{64}$/.test(value)
const validTime = value => typeof value === 'string' && Number.isFinite(Date.parse(value))
const uuid = value => typeof value === 'string' && /^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/i.test(value)

export function validateReviewableAnalyst(value, contextId) {
  if (!object(value) || !uuid(value.decision_id) || value.snapshot_id !== contextId || !snapshotId(contextId) ||
      !['valid', 'invalid_decision'].includes(value.status) || !['BUY', 'SELL', 'HOLD'].includes(value.action) ||
      !Number.isSafeInteger(value.quantity) || value.quantity < 0 || value.quantity > 1_000_000 ||
      (value.action === 'HOLD' ? value.quantity !== 0 : value.quantity === 0) ||
      typeof value.explanation !== 'string' || typeof value.provider !== 'string' || typeof value.model !== 'string' ||
      value.read_only !== true || value.execution_eligible !== false) {
    throw new AiRequestError('The analyst record is not a supported, matching read-only proposal.')
  }
  return value
}

export function validateReviewRecord(value, decisionId, contextId, expectedVisionId = undefined) {
  const verdict = value?.reviewer?.response?.verdict
  if (!object(value) || !uuid(value.review_id) || value.decision_id !== decisionId ||
      value.snapshot_id !== contextId || !snapshotId(contextId) ||
      (expectedVisionId !== undefined && value.vision_id !== expectedVisionId) ||
      !(value.vision_id === null || uuid(value.vision_id)) ||
      value.read_only !== true || value.execution_eligible !== false ||
      !['approved', 'rejected', 'provider_unavailable', 'provider_timeout', 'invalid_output', 'interrupted'].includes(value.status) ||
      !['approved', 'rejected'].includes(value.final_status) || !object(value.analyst) ||
      value.analyst.decision_id !== decisionId || value.analyst.snapshot_id !== contextId ||
      !object(value.python_validation) || typeof value.python_validation.valid !== 'boolean' ||
      !Array.isArray(value.python_validation.errors) || !value.python_validation.errors.every(item => typeof item === 'string') ||
      value.python_validation.valid !== (value.python_validation.errors.length === 0) ||
      !validTime(value.python_validation.checked_at) || !validTime(value.created_at) || !validTime(value.completed_at) ||
      !object(value.reviewer) || typeof value.reviewer.provider !== 'string' || typeof value.reviewer.model !== 'string' ||
      typeof value.reviewer.explanation !== 'string' ||
      !(value.reviewer.response === null || (object(value.reviewer.response) &&
        ['APPROVE', 'REJECT'].includes(verdict) && typeof value.reviewer.response.explanation === 'string' &&
        value.reviewer.response.snapshot_id === contextId && value.reviewer.response.decision_id === decisionId &&
        value.reviewer.response.action === value.analyst.action && value.reviewer.response.quantity === value.analyst.quantity &&
        ['BUY', 'SELL', 'HOLD'].includes(value.reviewer.response.action) &&
        Number.isSafeInteger(value.reviewer.response.quantity) && value.reviewer.response.quantity >= 0 &&
        value.reviewer.response.quantity <= 1_000_000 &&
        (value.reviewer.response.action === 'HOLD' ? value.reviewer.response.quantity === 0 : value.reviewer.response.quantity > 0) &&
        (verdict === 'APPROVE') === (value.reviewer.response.reason_code === 'supported') &&
        ['supported', 'unsupported_signal', 'insufficient_cash', 'insufficient_position', 'unsafe_quantity',
          'stale_snapshot', 'invalid_proposal', 'insufficient_evidence'].includes(value.reviewer.response.reason_code))) ||
      (value.final_status === 'approved' && (value.status !== 'approved' || !value.python_validation.valid || verdict !== 'APPROVE' || value.analyst.status !== 'valid')) ||
      (value.status === 'approved' && value.final_status !== 'approved')) {
    throw new AiRequestError('The saved review is malformed, contradictory, or belongs to a different read-only decision.')
  }
  return value
}

export function validateSnapshot(value, expectedId = null) {
  if (!object(value) || !snapshotId(value.snapshot_id) || (expectedId && value.snapshot_id !== expectedId) ||
      value.symbol !== 'AAPL' || !['1m', '5m', '15m', '1h', '1d'].includes(value.timeframe) ||
      !validTime(value.as_of) || !object(value.account) || !object(value.sma) ||
      !Number.isSafeInteger(value.sma.short_period) || !Number.isSafeInteger(value.sma.long_period) ||
      value.sma.short_period < 1 || value.sma.short_period >= value.sma.long_period || value.sma.long_period > 2000 ||
      !Array.isArray(value.candles) || !value.candles.length || !Array.isArray(value.metadata) ||
      !Array.isArray(value.sma_points) || value.candles.length !== value.metadata.length ||
      value.candles.length !== value.sma_points.length) throw new AiRequestError('The saved snapshot is incomplete or mismatched.')
  let previous = -Infinity
  for (let index = 0; index < value.candles.length; index++) {
    const candle = value.candles[index]
    const metadata = value.metadata[index]
    const point = value.sma_points[index]
    const time = Date.parse(candle?.timestamp)
    if (!Number.isFinite(time) || time <= previous || !object(metadata) || !object(point) ||
        metadata.timestamp !== candle.timestamp || point.timestamp !== candle.timestamp ||
        metadata.is_complete !== true || !validTime(metadata.interval_end) ||
        Date.parse(metadata.interval_end) <= time ||
        Date.parse(metadata.interval_end) > Date.parse(value.as_of) ||
        !['open', 'high', 'low', 'close'].every(key => Number.isFinite(candle[key]) && candle[key] > 0) ||
        candle.low > Math.min(candle.open, candle.close) || candle.high < Math.max(candle.open, candle.close) ||
        !(candle.volume === null || (Number.isSafeInteger(candle.volume) && candle.volume >= 0)) ||
        ![null, 'up', 'down'].includes(point.crossover) ||
        !['short', 'long'].every(key => point[key] === null || (Number.isFinite(point[key]) && point[key] > 0))) {
      throw new AiRequestError('The saved snapshot contains unfinished, future, or invalid chart data.')
    }
    previous = time
  }
  if (value.candle?.timestamp !== value.candles.at(-1).timestamp ||
      ['open', 'high', 'low', 'close', 'volume'].some(key => value.candle[key] !== value.candles.at(-1)[key]) ||
      ['short', 'long', 'crossover'].some(key => value.sma[key] !== value.sma_points.at(-1)[key]) ||
      value.sma.short === null || value.sma.long === null) {
    throw new AiRequestError('The selected candle does not match the saved snapshot.')
  }
  return value
}

function failureMessage(record) {
  if (typeof record?.explanation === 'string') return record.explanation
  if (Array.isArray(record?.validation_errors) && record.validation_errors.length) return record.validation_errors.join('; ')
  if (typeof record?.detail === 'string') return record.detail
  if (Array.isArray(record?.detail)) return record.detail.map(item => item.msg || 'Invalid request').join('; ')
  return 'The AI service is unavailable. Saved market data and paper balances are unchanged.'
}

export function createAiClient({ fetch: fetcher = (...args) => globalThis.fetch(...args) } = {}) {
  async function request(path, { data, signal } = {}) {
    const response = await fetcher(path, {
      method: data === undefined ? 'GET' : 'POST', signal,
      ...(data === undefined ? {} : { headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(data) }),
    })
    let value
    try { value = await response.json() } catch { throw new AiRequestError('The AI service returned an unreadable response.') }
    if (!response.ok) throw new AiRequestError(failureMessage(value), object(value) ? value : null)
    if (!object(value)) throw new AiRequestError('The AI service returned an invalid response.')
    return value
  }
  function validateRecord(value, id, key) {
    if (value.snapshot_id !== id || typeof value[key] !== 'string' || !value[key] ||
        typeof value.status !== 'string' || value.read_only !== true || value.execution_eligible !== false) {
      throw new AiRequestError('The AI result does not match this read-only snapshot.')
    }
    return value
  }
  async function reviewRequest(path, decisionId, contextId, { data, signal, visionId } = {}) {
    if (!uuid(decisionId) || !snapshotId(contextId)) throw new AiRequestError('Select a valid saved decision and matching snapshot.')
    if (visionId !== undefined && visionId !== null && !uuid(visionId)) throw new AiRequestError('Select a valid saved chart analysis.')
    try {
      return validateReviewRecord(await request(path, { data, signal }), decisionId, contextId, visionId)
    } catch (error) {
      if (error instanceof AiRequestError && error.record?.review_id && error.record?.completed_at) {
        validateReviewRecord(error.record, decisionId, contextId, visionId)
      }
      throw error
    }
  }
  return {
    async createSnapshot(data, signal) { return validateSnapshot(await request('/api/decision-snapshots', { data, signal })) },
    async getSnapshot(id, signal) {
      if (!snapshotId(id)) throw new AiRequestError('Enter a valid saved snapshot ID.')
      return validateSnapshot(await request(`/api/decision-snapshots/${id}`, { signal }), id)
    },
    async decide(id, signal) { return validateRecord(await request('/api/decisions', { data: { snapshot_id: id }, signal }), id, 'decision_id') },
    async getDecision(id, signal) {
      if (!/^[a-fA-F0-9-]{36}$/.test(id)) throw new AiRequestError('Enter a valid saved decision ID.')
      const value = await request(`/api/decisions/${id}`, { signal })
      if (value.decision_id !== id || !snapshotId(value.snapshot_id)) throw new AiRequestError('The saved decision is mismatched.')
      return validateRecord(value, value.snapshot_id, 'decision_id')
    },
    async vision(id, imageDataUrl, signal) {
      const value = validateRecord(await request('/api/vision', { data: { snapshot_id: id, image_data_url: imageDataUrl }, signal }), id, 'analysis_id')
      if (!object(value.answers) || !['BUY', 'SELL', 'HOLD'].includes(value.answers.action) ||
          !['up', 'down', 'none', 'unreadable'].includes(value.answers.crossover) ||
          !['sufficient', 'insufficient'].includes(value.answers.evidence) || typeof value.interpretation !== 'string') {
        throw new AiRequestError('The chart analysis returned malformed named answers.')
      }
      return value
    },
    async chat(id, question, context = {}, signal) {
      const value = validateRecord(await request('/api/chat', { data: { snapshot_id: id, question, ...context }, signal }), id, 'message_id')
      if (typeof value.grounded_answer !== 'string' || typeof value.interpretation !== 'string' || !Array.isArray(value.evidence_refs)) {
        throw new AiRequestError('The chat service returned an ungrounded or malformed answer.')
      }
      return value
    },
    async review(decisionId, contextId, visionId = null, signal) {
      return reviewRequest('/api/reviews', decisionId, contextId, {
        data: { decision_id: decisionId, ...(visionId ? { vision_id: visionId } : {}) }, signal, visionId,
      })
    },
    async getReviewForDecision(decisionId, contextId, signal) {
      return reviewRequest(`/api/decisions/${decisionId}/review`, decisionId, contextId, { signal })
    },
    async getReview(reviewId, decisionId, contextId, signal) {
      if (!uuid(reviewId)) throw new AiRequestError('Enter a valid saved review ID.')
      const result = await reviewRequest(`/api/reviews/${reviewId}`, decisionId, contextId, { signal })
      if (result.review_id !== reviewId) throw new AiRequestError('The saved review ID does not match the response.')
      return result
    },
  }
}

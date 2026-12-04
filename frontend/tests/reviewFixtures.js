// Constructed review records, never production market or account data.
export const snapshotId = 'ds_' + 'a'.repeat(64)
export const decisionId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7001'
export const reviewId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7002'
export const visionId = '3dc2f8ac-70f0-46ad-bd0a-d420a3db7003'
export const time = '2026-11-09T15:05:10+00:00'
export function analyst(overrides = {}) {
  return { decision_id: decisionId, snapshot_id: snapshotId, status: 'valid', action: 'BUY', quantity: 1,
    provider: 'mock', model: 'deterministic-v1', explanation: 'Recorded upward SMA crossover with sufficient cash.',
    provider_explanation: 'Constructed BUY proposal.', read_only: true, execution_eligible: false, ...overrides }
}
export function review(overrides = {}) {
  return { review_id: reviewId, decision_id: decisionId, snapshot_id: snapshotId, vision_id: null,
    analyst: analyst(), reviewer: { provider: 'mock-reviewer', model: 'independent-rules-v1',
      response: { verdict: 'APPROVE', reason_code: 'supported', explanation: 'Independent checks support this recorded proposal.',
        snapshot_id: snapshotId, decision_id: decisionId, action: 'BUY', quantity: 1 },
      explanation: 'Independent checks support this recorded proposal.' },
    python_validation: { valid: true, errors: [], checked_at: time },
    status: 'approved', final_status: 'approved', created_at: time, completed_at: time,
    read_only: true, execution_eligible: false, ...overrides }
}

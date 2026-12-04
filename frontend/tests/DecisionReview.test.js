import { flushPromises, mount } from '@vue/test-utils'
import { afterEach, expect, it, vi } from 'vitest'
import DecisionReview from '../src/components/DecisionReview.vue'
import { analyst, decisionId, review, reviewId, snapshotId, time, visionId } from './reviewFixtures'

const snapshot = () => ({ snapshot_id: snapshotId, as_of: time })
const response = (value, ok = true) => ({ ok, json: async () => value })
let wrapper
afterEach(() => { wrapper?.unmount(); wrapper = null; vi.unstubAllGlobals() })
function setup(fetch, props = {}) {
  vi.stubGlobal('fetch', fetch)
  wrapper = mount(DecisionReview, { props: { decision: analyst(), snapshot: snapshot(), ...props } })
}
async function click(label) {
  await wrapper.findAll('button').find(button => button.text() === label).trigger('click')
  await flushPromises()
}

it('shows analyst and approved independent reviewer facts without executing an order', async () => {
  const fetch = vi.fn().mockResolvedValue(response(review()))
  setup(fetch)
  expect(fetch).not.toHaveBeenCalled()
  expect(wrapper.text()).toContain('Constructed BUY proposal.')
  await click('Review decision')
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ decision_id: decisionId })
  expect(wrapper.get('[data-testid=review-status]').text()).toBe('Review · approved')
  expect(wrapper.get('[data-testid=review-verdict]').text()).toBe('APPROVE')
  expect(wrapper.get('[data-testid=review-python]').text()).toContain('Python validation: passed')
  expect(wrapper.get('[data-testid=review-id]').text()).toBe(reviewId)
  expect(wrapper.text()).toContain('approval is not current execution authorization')
  expect(fetch.mock.calls.every(([path]) => !path.includes('/orders'))).toBe(true)
})

it('renders a reviewer veto separately from a passing Python check', async () => {
  const veto = review({ status: 'rejected', final_status: 'rejected', reviewer: {
    provider: 'mock-reviewer', model: 'independent-rules-v1', explanation: 'Reviewer vetoed this signal.',
    response: { ...review().reviewer.response, verdict: 'REJECT', reason_code: 'unsupported_signal', explanation: 'Reviewer vetoed this signal.' },
  } })
  setup(vi.fn().mockResolvedValue(response(veto)))
  await click('Review decision')
  expect(wrapper.get('[data-testid=review-status]').text()).toContain('rejected')
  expect(wrapper.get('[data-testid=review-verdict]').text()).toBe('REJECT')
  expect(wrapper.get('[data-testid=review-python]').text()).toContain('passed')
  expect(wrapper.text()).toContain('Reviewer vetoed')
})

it('makes Python rejection visible even when the reviewer approves an unaffordable proposal', async () => {
  const rejected = review({ status: 'rejected', final_status: 'rejected',
    python_validation: { valid: false, errors: ['Insufficient simulated cash'], checked_at: time } })
  setup(vi.fn().mockResolvedValue(response(rejected)))
  await click('Review decision')
  expect(wrapper.get('[data-testid=review-verdict]').text()).toBe('APPROVE')
  expect(wrapper.get('[data-testid=review-python]').text()).toContain('Python validation: rejected')
  expect(wrapper.text()).toContain('Insufficient simulated cash')
  expect(wrapper.get('[data-testid=review-status]').text()).toContain('rejected')
})

it.each(['provider_unavailable', 'provider_timeout', 'invalid_output', 'interrupted'])('displays saved %s outcomes returned with HTTP failures', async status => {
  const failed = review({ status, final_status: 'rejected', explanation: 'Recorded reviewer failure.',
    reviewer: { provider: 'mock-reviewer', model: 'independent-rules-v1', response: null, explanation: 'No usable reviewer reply.' } })
  setup(vi.fn().mockResolvedValue(response(failed, false)))
  await click('Review decision')
  expect(wrapper.get('[role=alert]').text()).toContain('Recorded reviewer failure')
  expect(wrapper.get('[data-testid=review-status]').text()).toContain(status)
  expect(wrapper.get('[data-testid=review-status]').text()).toContain('rejected')
  expect(wrapper.get('[data-testid=review-verdict]').text()).toContain('No valid reviewer verdict')
})

it('retries with identical decision evidence and loads saved results without another analysis endpoint', async () => {
  const saved = review({ vision_id: visionId })
  const fetch = vi.fn().mockResolvedValue(response(saved))
  setup(fetch, { vision: { analysis_id: visionId, snapshot_id: snapshotId, status: 'valid' } })
  await click('Review decision'); await click('Review decision'); await click('Reload saved review')
  expect(fetch.mock.calls.slice(0, 2).map(([, request]) => JSON.parse(request.body))).toEqual([
    { decision_id: decisionId, vision_id: visionId }, { decision_id: decisionId, vision_id: visionId },
  ])
  expect(fetch.mock.calls[2][0]).toBe(`/api/decisions/${decisionId}/review`)
  expect(fetch.mock.calls[2][1].method).toBe('GET')
  expect(wrapper.get('[data-testid=review-id]').text()).toBe(reviewId)
})

it('does not attach invalid or mismatched image analysis to the reviewer request', async () => {
  const fetch = vi.fn().mockResolvedValue(response(review()))
  setup(fetch, { vision: { analysis_id: visionId, snapshot_id: 'ds_' + 'b'.repeat(64), status: 'valid' } })
  await click('Review decision')
  expect(JSON.parse(fetch.mock.calls[0][1].body)).toEqual({ decision_id: decisionId })
  expect(wrapper.text()).toContain('not valid matching evidence')
})

it('rejects mismatched or execution-eligible review responses', async () => {
  setup(vi.fn().mockResolvedValue(response(review({ execution_eligible: true }))))
  await click('Review decision')
  expect(wrapper.find('[data-testid=review-status]').exists()).toBe(false)
  expect(wrapper.get('[role=alert]').text()).toContain('malformed, contradictory')
})

it('shows in-progress retries as a pending-record error without inventing a completed review', async () => {
  setup(vi.fn().mockResolvedValue(response({ status: 'in_progress', review_id: reviewId,
    explanation: 'Review is already in progress.', read_only: true, execution_eligible: false }, false)))
  await click('Review decision')
  expect(wrapper.get('[role=alert]').text()).toContain('already in progress')
  expect(wrapper.find('[data-testid=review-status]').exists()).toBe(false)
})

it('ignores late replies after changing the analyst and aborts on unmount', async () => {
  let finish
  const fetch = vi.fn(() => new Promise(resolve => { finish = resolve }))
  setup(fetch)
  await wrapper.findAll('button')[0].trigger('click')
  const signal = fetch.mock.calls[0][1].signal
  await wrapper.setProps({ decision: analyst({ decision_id: '3dc2f8ac-70f0-46ad-bd0a-d420a3db7004' }) })
  expect(signal.aborted).toBe(true)
  finish(response(review())); await flushPromises()
  expect(wrapper.find('[data-testid=review-status]').exists()).toBe(false)
  await wrapper.findAll('button')[0].trigger('click')
  const pending = fetch.mock.calls[1][1].signal
  wrapper.unmount(); wrapper = null
  expect(pending.aborted).toBe(true)
})

it('hydrates an audited review embedded in a saved decision without fetching', () => {
  const fetch = vi.fn()
  setup(fetch, { decision: analyst({ review: review() }) })
  expect(wrapper.get('[data-testid=review-id]').text()).toBe(reviewId)
  expect(fetch).not.toHaveBeenCalled()
})

it('keeps malformed analyst records out of the review request', () => {
  setup(vi.fn(), { decision: analyst({ action: null, quantity: null, status: 'invalid_output' }) })
  expect(wrapper.findAll('button')[0].element.disabled).toBe(true)
  expect(wrapper.text()).toContain('no supported, well-formed proposal')
})

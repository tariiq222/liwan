import { requireRequestSession } from '../../utils/apiSessionAdmission'
import { assertSameSiteJson } from '../../utils/same-site'
import { assertMayRequest, claimFeedback, feedbackAvailableTo, feedbackIdentity, feedbackSession, feedbackTarget, parseFeedbackInput, sendFeedback, type FeedbackConfig } from '../../utils/feedback-intake'
import { boundedTenantJson, withTenantBody } from '../../utils/tenantTransport'

// The longest body the contract accepts (subject 200, text 5000, page 2048 characters) in 4-byte UTF-8 with JSON escaping.
const MAX_FEEDBACK_BODY = 48 * 1024

// The browser sends five fields. The user comes from the session and the tenant from the server, so nothing else is read.
export default defineEventHandler(async (event) => {
  assertSameSiteJson(event)
  setResponseHeader(event, 'cache-control', 'no-store')
  // Before the target, so a request without a session never learns whether the intake is set up.
  await requireRequestSession(event)
  const config = useRuntimeConfig(event) as FeedbackConfig
  const target = feedbackTarget(event, config)
  if (!target) throw createError({ statusCode: 404, data: { code: 'not_found' } })
  const me = await feedbackSession(event, config, target)
  if (!feedbackAvailableTo(me)) throw createError({ statusCode: 404, data: { code: 'not_found' } })
  // The body place covers the read only: neither the session step nor a slow vendor may stall the other writes of this process.
  const raw = await withTenantBody(event, 'session', () => boundedTenantJson(event, MAX_FEEDBACK_BODY))
  const input = parseFeedbackInput(raw)
  assertMayRequest(input.type, me)
  const sender = feedbackIdentity(me)
  const release = claimFeedback(`${target.tenantId}:${me.id}`)
  if (!release) throw createError({ statusCode: 429, data: { code: 'rate_limited' } })
  try {
    const answer = await sendFeedback(event, target, input, sender)
    setResponseStatus(event, 201)
    return answer
  } finally { release() }
})

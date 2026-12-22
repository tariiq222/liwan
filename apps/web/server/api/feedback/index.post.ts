import { assertSameSiteJson } from '../../utils/same-site'
import { allowFeedback, feedbackAvailableTo, feedbackSession, feedbackTarget, parseFeedbackInput, requireSessionCookie, sendFeedback, type FeedbackConfig } from '../../utils/feedback-intake'
import { boundedTenantJson, withTenantBody } from '../../utils/tenantTransport'

// A feedback body is a subject, a text of at most 5000 characters, a page path and a kind; 16 KiB is generous for all of them.
const MAX_FEEDBACK_BODY = 16 * 1024

// The browser sends five fields. The user comes from the session and the tenant from the server, so nothing else is read.
export default defineEventHandler(async (event) => {
  assertSameSiteJson(event)
  setResponseHeader(event, 'cache-control', 'no-store')
  requireSessionCookie(event)
  return withTenantBody(event, 'session', async () => {
    const raw = await boundedTenantJson(event, MAX_FEEDBACK_BODY)
    const config = useRuntimeConfig(event) as FeedbackConfig
    const target = feedbackTarget(event, config)
    if (!target) throw createError({ statusCode: 404, data: { code: 'not_found' } })
    const me = await feedbackSession(event, config, target)
    if (!feedbackAvailableTo(me)) throw createError({ statusCode: 404, data: { code: 'not_found' } })
    const input = parseFeedbackInput(raw)
    if (!allowFeedback(`${target.tenantId}:${me.id}`)) throw createError({ statusCode: 429, data: { code: 'rate_limited' } })
    const answer = await sendFeedback(event, target, input, me)
    setResponseStatus(event, 201)
    return answer
  })
})

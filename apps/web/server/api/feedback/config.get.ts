import { requireRequestSession } from '../../utils/apiSessionAdmission'
import { feedbackAvailableTo, feedbackSession, feedbackTarget, type FeedbackConfig } from '../../utils/feedback-intake'

// Whether the feedback form may be offered: the intake is set up, this tenant holds a key, and the install is SaaS.
// Never carries the key or the intake address.
export default defineEventHandler(async (event) => {
  setResponseHeader(event, 'cache-control', 'no-store')
  // Before the target, so a request without a session never learns whether the intake is set up.
  await requireRequestSession(event)
  const config = useRuntimeConfig(event) as FeedbackConfig
  const target = feedbackTarget(event, config)
  if (!target) return { configured: false }
  return { configured: feedbackAvailableTo(await feedbackSession(event, config, target)) }
})

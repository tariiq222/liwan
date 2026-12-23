// Part of the isolated UI mock stack: the vendor Helpdesk intake the web server calls for the in-product feedback form
// (`POST /api/v1/integration/helpdesk/tickets`). Like the real intake it answers by key alone, never by session, and any
// refusal (no key, a wrong key, a body that is not an object) is the same bare 404. The key is the one in
// `feedback-intake-keys.json`, which the stack launchers hand to the web server as NUXT_FEEDBACK_INTAKE_KEYS_FILE.
// Any valid request answers 201 with a fake ticket; its next step follows Accept-Language.
export const FEEDBACK_MOCK_KEY = 'mock-feedback-intake-key-0123456789abcdef'

const INTAKE_PATH = '/api/v1/integration/helpdesk/tickets'
const NEXT_STEP = {
  ar: 'استلمنا طلبك وسيتواصل معك فريق الدعم قريبا.',
  en: 'We received your request and the support team will get back to you soon.',
}
let nextTicket = 1

export async function handleFeedbackIntake(req, res, path, { json, readBody }) {
  if (req.method !== 'POST' || path !== INTAKE_PATH) return false
  const refuse = () => json(res, 404, {})
  if (req.headers.authorization !== `Bearer ${FEEDBACK_MOCK_KEY}`) { refuse(); return true }
  let body
  try { body = JSON.parse(await readBody(req) || '') } catch { body = null }
  if (!body || typeof body !== 'object' || Array.isArray(body)) { refuse(); return true }
  const number = `HD-${String(nextTicket++).padStart(4, '0')}`
  json(res, 201, {
    ticket_number: number,
    follow_up_url: `https://support.example.test/my/tickets/${number}`,
    next_step: NEXT_STEP[req.headers['accept-language'] === 'en' ? 'en' : 'ar'],
  })
  return true
}

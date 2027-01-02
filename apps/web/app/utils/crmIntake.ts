import {
  CrmIntakeCreateSchema,
  CrmIntakePatchSchema,
  type CrmIntake,
  type CrmIntakeCreate,
  type CrmIntakeDedup,
  type CrmIntakeMode,
  type CrmIntakePatch,
  type IntegrationSite,
  type CrmIntakeSubmissionPurpose,
} from '@liwan/contracts'
import type { ZodError } from 'zod'

/** The model integration keys of the lead scope are bound to (the intake record). */
export const CRM_INTAKE_MODEL = 'crm.lead.intake'
/** The scope of the keys a lead intake takes. */
export const CRM_INTAKE_SCOPE = 'crm.leads.create'
/** The route an outside caller posts one lead to, below the company's own host. */
export const CRM_INTAKE_LEAD_PATH = '/api/v1/integration/crm/leads'
/** The component a website switches on to send its forms here, and the field of the site that maps each form to an intake. */
const LEAD_FORM_COMPONENT = 'crm.lead_form'
const LEAD_FORMS_FIELD = 'crm_form_ids'
/** The form name the lead route assumes when a request names none. */
const DEFAULT_FORM_NAME = 'default'

/** What the intake form holds; the body is built from it and checked with the contract's own schema. */
export interface CrmIntakeDraft {
  name: string
  mode: CrmIntakeMode
  active: boolean
  sourceId: number | null
  userId: number | null
  dedup: CrmIntakeDedup
  allowSalesRequests: boolean
  submissionPurpose: CrmIntakeSubmissionPurpose
  businessEmailOnly: boolean
  rateLimit: string
}

export function crmIntakeDraftOf(intake?: CrmIntake): CrmIntakeDraft {
  return {
    name: intake?.name ?? '',
    mode: intake?.mode ?? 'server',
    active: intake?.active ?? true,
    sourceId: intake?.source_id ?? null,
    userId: intake?.user_id ?? null,
    dedup: intake?.dedup ?? 'email_or_phone',
    businessEmailOnly: intake?.business_email_only ?? false,
    allowSalesRequests: intake?.allow_sales_requests ?? false,
    submissionPurpose: intake?.submission_purpose ?? 'any',
    rateLimit: String(intake?.rate_limit_per_minute ?? 60),
  }
}

const number = (text: string) => (text.trim() === '' ? Number.NaN : Number(text))

/** The first problem per form field of a failed schema check, as locale keys under `crm.settings.intakes.errors`. */
export function crmIntakeFieldErrors(error: ZodError): Record<string, string> {
  const errors: Record<string, string> = {}
  for (const issue of error.issues) {
    const field = String(issue.path[0] ?? 'name')
    errors[field] ??= field === 'submission_purpose' ? 'purposeRequiresServerSales' : field === 'rate_limit_per_minute' ? 'limitRange' : field === 'source_id' ? 'sourceRequired' : 'nameRequired'
  }
  return errors
}

/** The create body of a draft, checked with the contract's schema (the same rules as the server), or the errors per field. */
export function crmIntakeCreateBody(draft: CrmIntakeDraft): { body: CrmIntakeCreate } | { errors: Record<string, string> } {
  const parsed = CrmIntakeCreateSchema.safeParse({
    mode: draft.mode,
    name: draft.name,
    active: draft.active,
    source_id: draft.sourceId ?? Number.NaN,
    user_id: draft.userId,
    dedup: draft.dedup,
    business_email_only: draft.businessEmailOnly,
    allow_sales_requests: draft.mode === 'server' && draft.allowSalesRequests,
    submission_purpose: draft.submissionPurpose,
    rate_limit_per_minute: number(draft.rateLimit),
  })
  return parsed.success ? { body: parsed.data } : { errors: crmIntakeFieldErrors(parsed.error) }
}

/** The patch of a draft against the intake it was made from: only what changed, with the revision. `null` when nothing did. */
export function crmIntakePatchBody(intake: CrmIntake, draft: CrmIntakeDraft): { body: CrmIntakePatch | null } | { errors: Record<string, string> } {
  const checked = crmIntakeCreateBody(draft)
  if ('errors' in checked) return checked
  const changes: Record<string, unknown> = {}
  if (draft.name.trim() !== intake.name) changes.name = draft.name
  if (draft.active !== intake.active) changes.active = draft.active
  if (draft.sourceId !== intake.source_id) changes.source_id = draft.sourceId ?? Number.NaN
  if (draft.userId !== intake.user_id) changes.user_id = draft.userId
  if (draft.dedup !== intake.dedup) changes.dedup = draft.dedup
  if (draft.mode === 'server' && draft.allowSalesRequests !== intake.allow_sales_requests) changes.allow_sales_requests = draft.allowSalesRequests
  if (draft.submissionPurpose !== intake.submission_purpose) changes.submission_purpose = draft.submissionPurpose
  if (draft.businessEmailOnly !== intake.business_email_only) changes.business_email_only = draft.businessEmailOnly
  if (number(draft.rateLimit) !== intake.rate_limit_per_minute) changes.rate_limit_per_minute = number(draft.rateLimit)
  if (Object.keys(changes).length === 0) return { body: null }
  const parsed = CrmIntakePatchSchema.safeParse({ ...changes, revision: intake.revision })
  return parsed.success ? { body: parsed.data } : { errors: crmIntakeFieldErrors(parsed.error) }
}

/** One form of a website that sends to an intake. */
export interface CrmIntakeSiteForm {
  siteId: number
  siteName: string
  formName: string
  /** The public key of the website's Turnstile widget; null while the website has no Turnstile account. */
  turnstileSiteKey: string | null
  /** Why it sends nothing now: the whole website is switched off, or only its lead form is. Null while it sends. */
  stopped: 'site' | 'leadForm' | null
}

/** The website forms that lead to one intake, the ones that send nothing now included. */
export function crmIntakeSiteForms(sites: readonly IntegrationSite[], intakeId: number): CrmIntakeSiteForm[] {
  return sites.flatMap((site) => {
    const component = site.components.find(item => item.key === LEAD_FORM_COMPONENT)
    const stopped = !site.active ? 'site' : !component?.enabled ? 'leadForm' : null
    const rows = (component?.values[LEAD_FORMS_FIELD] ?? []) as { name?: unknown; intake_id?: { id?: number } }[]
    return rows
      .filter(row => row.intake_id?.id === intakeId)
      .map(row => ({ siteId: site.id, siteName: site.name, formName: String(row.name), turnstileSiteKey: site.human_check_connection?.site_key ?? null, stopped }))
  })
}

export interface CrmIntakeSnippetInput {
  /** `https://<the company's host>`: the address the form posts to. */
  origin: string
  /** The website's public Turnstile site key; null while it has no Turnstile account. */
  siteKey: string | null
  /** The website's name for this form; the lead route assumes `default` when a request names none. */
  formName: string
  labels: { name: string; email: string; phone: string; message: string; submit: string; sent: string; failed: string }
}

const SITE_KEY_PLACEHOLDER = 'YOUR_TURNSTILE_SITE_KEY'
const KEY_PLACEHOLDER = 'YOUR_WEBSITE_KEY'

/** The attribute-safe form of a visible label: the labels are the customer's own words, the rest is fixed text. */
const attr = (text: string) => text.replace(/&/g, '&amp;').replace(/"/g, '&quot;').replace(/</g, '&lt;')
const js = (text: string) => JSON.stringify(text).replace(/</g, '\\u003c')

/** One copyable HTML form with the Turnstile widget that posts a lead as JSON with the website's key. */
export function crmIntakeSnippet({ origin, siteKey, formName, labels }: CrmIntakeSnippetInput): string {
  const formLine = formName === DEFAULT_FORM_NAME ? '' : `\n        body.form = ${js(formName)}`
  return `<form id="liwan-lead-form">
  <input name="name" placeholder="${attr(labels.name)}" required>
  <input name="email" type="email" placeholder="${attr(labels.email)}">
  <input name="phone" type="tel" placeholder="${attr(labels.phone)}">
  <textarea name="message" placeholder="${attr(labels.message)}"></textarea>
  <div class="cf-turnstile" data-sitekey="${attr(siteKey ?? SITE_KEY_PLACEHOLDER)}"></div>
  <button type="submit">${attr(labels.submit)}</button>
  <p id="liwan-lead-status" role="status"></p>
</form>
<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>
<script>
  (() => {
    const form = document.getElementById('liwan-lead-form')
    const status = document.getElementById('liwan-lead-status')
    const button = form.querySelector('button[type="submit"]')
    let sending = false
    form.addEventListener('submit', async (event) => {
      event.preventDefault()
      // One request at a time: the human-check token is single use, so a second send would only fail.
      if (sending) return
      sending = true
      button.disabled = true
      try {
        const data = new FormData(form)
        const body = {}
        for (const field of ['name', 'email', 'phone', 'message']) {
          const value = String(data.get(field) ?? '').trim()
          if (value) body[field] = value
        }${formLine}
        // The page address without its query or fragment, which can hold anything and make it too long (the limit is 2048).
        const page = location.origin + location.pathname
        if (location.protocol === 'https:' && page.length <= 2048) body.page_url = page
        const token = data.get('cf-turnstile-response')
        if (token) body.human_check_token = token
        const response = await fetch(${js(origin + CRM_INTAKE_LEAD_PATH)}, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', Authorization: 'Bearer ${KEY_PLACEHOLDER}' },
          body: JSON.stringify(body),
        }).catch(() => null)
        status.textContent = response && response.ok ? ${js(labels.sent)} : ${js(labels.failed)}
        if (response && response.ok) form.reset()
      } finally {
        if (window.turnstile) window.turnstile.reset()
        sending = false
        button.disabled = false
      }
    })
  })()
</script>
`
}

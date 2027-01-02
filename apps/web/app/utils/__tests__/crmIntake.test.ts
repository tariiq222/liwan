import { describe, expect, it } from 'vitest'
import type { CrmIntake, IntegrationSite } from '@liwan/contracts'
import { crmIntakeCreateBody, crmIntakeDraftOf, crmIntakePatchBody, crmIntakeSiteForms, crmIntakeSnippet } from '../crmIntake'

const intake: CrmIntake = {
  id: 4,
  name: 'نموذج الموقع',
  active: true,
  mode: 'web_form',
  source_id: 2,
  source_name: 'الموقع',
  source_code: 'website',
  team_id: null,
  team_name: null,
  user_id: 9,
  user_name: 'سارة',
  tag_ids: [],
  tags: [],
  dedup: 'email_or_phone',
  business_email_only: false, allow_sales_requests: false, submission_purpose: 'any',
  rate_limit_per_minute: 60,
  revision: 3,
}

describe('crmIntakeCreateBody', () => {
  it('builds a server intake from the trimmed draft', () => {
    const draft = { ...crmIntakeDraftOf(), name: ' طلبات النظام ', sourceId: 2 }
    expect(crmIntakeCreateBody(draft)).toMatchObject({ body: { mode: 'server', name: 'طلبات النظام', source_id: 2 } })
  })

  it('builds an intake body without human_check and per_client_limit_per_minute', () => {
    const draft = { ...crmIntakeDraftOf(), mode: 'web_form' as const, name: 'نموذج', sourceId: 2 }
    const result = crmIntakeCreateBody(draft)
    expect(result).toMatchObject({ body: { mode: 'web_form' } })
    const keys = Object.keys('body' in result ? result.body : {})
    expect(keys).not.toContain('human_check')
    expect(keys).not.toContain('per_client_limit_per_minute')
  })

  it('names the fields that are wrong', () => {
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: '  ', sourceId: null })).toEqual({ errors: { name: 'nameRequired', source_id: 'sourceRequired' } })
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: 'x', sourceId: 2, rateLimit: '' })).toEqual({ errors: { rate_limit_per_minute: 'limitRange' } })
  })
})

describe('crmIntakePatchBody', () => {
  it('sends nothing when nothing changed', () => {
    expect(crmIntakePatchBody(intake, crmIntakeDraftOf(intake))).toEqual({ body: null })
  })

  it('sends only what changed, with the revision', () => {
    const draft = { ...crmIntakeDraftOf(intake), active: false, userId: null, rateLimit: '120' }
    expect(crmIntakePatchBody(intake, draft)).toEqual({ body: { active: false, user_id: null, rate_limit_per_minute: 120, revision: 3 } })
  })

  it('refuses a limit outside its range', () => {
    expect(crmIntakePatchBody(intake, { ...crmIntakeDraftOf(intake), rateLimit: '0' })).toEqual({ errors: { rate_limit_per_minute: 'limitRange' } })
  })
})

describe('crmIntakeSnippet', () => {
  const labels = { name: 'الاسم', email: 'البريد', phone: 'الجوال', message: 'رسالة', submit: 'إرسال', sent: 'وصل', failed: 'فشل' }

  it('posts to the lead route with the site key and no real key', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', formName: 'default', labels })
    expect(code).toContain('data-sitekey="0x4AAAA"')
    expect(code).toContain('"https://acme.example/api/v1/integration/crm/leads"')
    expect(code).toContain('Bearer YOUR_WEBSITE_KEY')
    expect(code).toContain('human_check_token')
    expect(code).not.toContain('liwan_pk_')
  })

  it('adds form to the snippet body for a named form and omits it for default', () => {
    const snippet = (formName: string) => crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', formName, labels })
    expect(snippet('landing_page')).toContain('body.form = "landing_page"')
    expect(snippet('default')).not.toContain('body.form')
  })

  it('sends the page without its query and fragment, and only one request at a time', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', formName: 'default', labels })
    expect(code).toContain('location.origin + location.pathname')
    expect(code).not.toContain('location.href')
    expect(code).toContain('page.length <= 2048')
    expect(code).toContain('if (sending) return')
    expect(code).toContain('button.disabled = true')
    expect(code).toContain('button.disabled = false')
  })

  it('keeps its script out of the host page globals', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', formName: 'default', labels })
    const body = code.slice(code.indexOf('<script>\n') + '<script>\n'.length, code.lastIndexOf('</script>'))
    expect(body.trimStart().startsWith('(() => {')).toBe(true)
    expect(body.trimEnd().endsWith('})()')).toBe(true)
    // Every top-level binding sits inside the function: nothing is declared at column 2 but the wrapper itself.
    expect(body).not.toMatch(/^ {2}(const|let|var) /m)
  })

  it('shows a placeholder while no site key exists and escapes the labels', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: null, formName: 'default', labels: { ...labels, name: 'a"<b' } })
    expect(code).toContain('data-sitekey="YOUR_TURNSTILE_SITE_KEY"')
    expect(code).toContain('placeholder="a&quot;&lt;b"')
  })
})

describe('sales-request intake opt-in', () => {
  it('keeps sales handling off by default and explicitly sends server opt-in', () => {
    expect(crmIntakeDraftOf().allowSalesRequests).toBe(false)
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: 'Demo', sourceId: 2, allowSalesRequests: true })).toMatchObject({ body: { allow_sales_requests: true } })
  })
  it('sends a revisioned opt-in change and strips it from public forms', () => {
    const server = { ...intake, mode: 'server' as const, allow_sales_requests: false }
    expect(crmIntakePatchBody(server, { ...crmIntakeDraftOf(server), allowSalesRequests: true })).toEqual({ body: { revision: 3, allow_sales_requests: true } })
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: 'Public', sourceId: 2, mode: 'web_form', allowSalesRequests: true })).toMatchObject({ body: { allow_sales_requests: false } })
  })
})

describe('crmIntakeSiteForms', () => {
  const row = (id: number, name: string, intakeId: number) => ({ id, name, intake_id: { id: intakeId, name: 'قناة' } })
  const leadForm = (rows: ReturnType<typeof row>[], enabled = true) => ({ key: 'crm.lead_form', enabled, values: { crm_form_ids: rows } })
  const site = (id: number, over: Partial<IntegrationSite> = {}): IntegrationSite => ({
    id,
    company_id: 1,
    name: `موقع ${id}`,
    active: true,
    revision: 1,
    created_at: '2030-01-10T09:00:00Z',
    human_check_connection: { id: 5, label: '', site_key: `0x-${id}` },
    visitor_limit_per_minute: 5,
    key: { prefix: 'Zx8yW7vU6tSr', allowed_origins: ['https://www.example.com'], rate_limit_per_minute: 60, last_used_at: null, rotated_at: null },
    components: [],
    ...over,
  })

  it('lists the site forms that send to this intake and no other', () => {
    const list = [
      site(1, { components: [leadForm([row(1, 'default', 4), row(2, 'other', 9), row(3, 'landing', 4)])] }),
      site(2, { human_check_connection: null, components: [leadForm([row(4, 'default', 4)])] }),
      site(3, { components: [leadForm([row(5, 'default', 9)]), { key: 'x.other', enabled: true, values: { crm_form_ids: [row(6, 'default', 4)] } }] }),
    ]
    expect(crmIntakeSiteForms(list, 4)).toEqual([
      { siteId: 1, siteName: 'موقع 1', formName: 'default', turnstileSiteKey: '0x-1', stopped: null },
      { siteId: 1, siteName: 'موقع 1', formName: 'landing', turnstileSiteKey: '0x-1', stopped: null },
      { siteId: 2, siteName: 'موقع 2', formName: 'default', turnstileSiteKey: null, stopped: null },
    ])
  })

  it('keeps a paused website and a switched-off lead form, and says which of the two stops the form', () => {
    const list = [
      site(1, { active: false, components: [leadForm([row(1, 'default', 4)])] }),
      site(2, { components: [leadForm([row(2, 'default', 4)], false)] }),
      site(3, { active: false, components: [leadForm([row(3, 'default', 4)], false)] }),
    ]
    expect(crmIntakeSiteForms(list, 4).map(form => [form.siteId, form.stopped])).toEqual([[1, 'site'], [2, 'leadForm'], [3, 'site']])
  })
})

describe('intake purpose drafts', () => {
  const server: CrmIntake = { ...intake, mode: 'server', allow_sales_requests: true, submission_purpose: 'registration' }

  it('defaults general intakes to any and preserves the saved purpose', () => {
    expect(crmIntakeDraftOf().submissionPurpose).toBe('any')
    expect(crmIntakeDraftOf(server).submissionPurpose).toBe('registration')
    expect(crmIntakePatchBody(server, crmIntakeDraftOf(server))).toEqual({ body: null })
  })

  it.each(['registration', 'quote'] as const)('creates %s only with server identity review enabled', submissionPurpose => {
    const draft = { ...crmIntakeDraftOf(), name: 'Purpose', sourceId: 2, submissionPurpose, allowSalesRequests: true }
    expect(crmIntakeCreateBody(draft)).toMatchObject({ body: { submission_purpose: submissionPurpose, allow_sales_requests: true } })
    expect(crmIntakeCreateBody({ ...draft, allowSalesRequests: false })).toEqual({ errors: { submission_purpose: 'purposeRequiresServerSales' } })
    expect(crmIntakeCreateBody({ ...draft, mode: 'web_form' })).toEqual({ errors: { submission_purpose: 'purposeRequiresServerSales' } })
  })

  it('changes purpose with a revision and rejects disabling identity review without explicit widening', () => {
    expect(crmIntakePatchBody(server, { ...crmIntakeDraftOf(server), submissionPurpose: 'quote' })).toEqual({ body: { revision: 3, submission_purpose: 'quote' } })
    expect(crmIntakePatchBody(server, { ...crmIntakeDraftOf(server), allowSalesRequests: false })).toEqual({ errors: { submission_purpose: 'purposeRequiresServerSales' } })
    expect(crmIntakePatchBody(server, { ...crmIntakeDraftOf(server), submissionPurpose: 'any', allowSalesRequests: false })).toEqual({ body: { revision: 3, submission_purpose: 'any', allow_sales_requests: false } })
  })
})

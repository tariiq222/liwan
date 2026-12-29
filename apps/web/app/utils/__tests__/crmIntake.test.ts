import { describe, expect, it } from 'vitest'
import type { CrmIntake } from '@liwan/contracts'
import { crmIntakeCreateBody, crmIntakeDraftOf, crmIntakePatchBody, crmIntakeSnippet } from '../crmIntake'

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
  business_email_only: false, allow_sales_requests: false,
  human_check: 'turnstile',
  human_check_available: true,
  turnstile_site_key: '0x4AAAA',
  rate_limit_per_minute: 60,
  per_client_limit_per_minute: 5,
  revision: 3,
}

describe('crmIntakeCreateBody', () => {
  it('builds a server intake with the human check off', () => {
    const draft = { ...crmIntakeDraftOf(), name: ' طلبات النظام ', sourceId: 2 }
    expect(crmIntakeCreateBody(draft)).toMatchObject({ body: { mode: 'server', name: 'طلبات النظام', source_id: 2, human_check: 'off' } })
  })

  it('forces Turnstile on a web form', () => {
    const draft = { ...crmIntakeDraftOf(), mode: 'web_form' as const, name: 'نموذج', sourceId: 2 }
    expect(crmIntakeCreateBody(draft)).toMatchObject({ body: { mode: 'web_form', human_check: 'turnstile' } })
  })

  it('names the fields that are wrong', () => {
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: '  ', sourceId: null })).toEqual({ errors: { name: 'nameRequired', source_id: 'sourceRequired' } })
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: 'x', sourceId: 2, rateLimit: '', perClientLimit: '61' })).toEqual({ errors: { rate_limit_per_minute: 'limitRange', per_client_limit_per_minute: 'limitRange' } })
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
    expect(crmIntakePatchBody(intake, { ...crmIntakeDraftOf(intake), perClientLimit: '0' })).toEqual({ errors: { per_client_limit_per_minute: 'limitRange' } })
  })
})

describe('crmIntakeSnippet', () => {
  const labels = { name: 'الاسم', email: 'البريد', phone: 'الجوال', message: 'رسالة', submit: 'إرسال', sent: 'وصل', failed: 'فشل' }

  it('posts to the lead route with the site key and no real key', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', labels })
    expect(code).toContain('data-sitekey="0x4AAAA"')
    expect(code).toContain('"https://acme.example/api/v1/integration/crm/leads"')
    expect(code).toContain('Bearer YOUR_PUBLISHABLE_KEY')
    expect(code).toContain('human_check_token')
    expect(code).not.toContain('liwan_pk_')
  })

  it('sends the page without its query and fragment, and only one request at a time', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', labels })
    expect(code).toContain('location.origin + location.pathname')
    expect(code).not.toContain('location.href')
    expect(code).toContain('page.length <= 2048')
    expect(code).toContain('if (sending) return')
    expect(code).toContain('button.disabled = true')
    expect(code).toContain('button.disabled = false')
  })

  it('keeps its script out of the host page globals', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: '0x4AAAA', labels })
    const body = code.slice(code.indexOf('<script>\n') + '<script>\n'.length, code.lastIndexOf('</script>'))
    expect(body.trimStart().startsWith('(() => {')).toBe(true)
    expect(body.trimEnd().endsWith('})()')).toBe(true)
    // Every top-level binding sits inside the function: nothing is declared at column 2 but the wrapper itself.
    expect(body).not.toMatch(/^ {2}(const|let|var) /m)
  })

  it('shows a placeholder while no site key exists and escapes the labels', () => {
    const code = crmIntakeSnippet({ origin: 'https://acme.example', siteKey: null, labels: { ...labels, name: 'a"<b' } })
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
    const server = { ...intake, mode: 'server' as const, human_check: 'off' as const, allow_sales_requests: false }
    expect(crmIntakePatchBody(server, { ...crmIntakeDraftOf(server), allowSalesRequests: true })).toEqual({ body: { revision: 3, allow_sales_requests: true } })
    expect(crmIntakeCreateBody({ ...crmIntakeDraftOf(), name: 'Public', sourceId: 2, mode: 'web_form', allowSalesRequests: true })).toMatchObject({ body: { allow_sales_requests: false } })
  })
})

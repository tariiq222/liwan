import { describe, expect, it } from 'vitest'
import { IntegrationSiteSchema, type IntegrationSiteComponentDefinition } from '@liwan/contracts'
import {
  componentDraftOf, componentUpdateBodyFor, humanCheckConnections, integrationSiteKeyPrefixLabel, integrationSiteSnippet,
  isStaleSite, siteCreateBodyFor, siteDraftOf, siteFieldHint, siteLabel, siteUpdateBodyFor, type IntegrationSiteDraft,
} from '../integrationSites'
import { ApiError } from '../../composables/useApi'
import { connections, providers, turnstile, turnstileProvider } from '../../../stories/settings/integrationFixtures'

const draft = (patch: Partial<IntegrationSiteDraft> = {}): IntegrationSiteDraft => ({
  name: 'موقع الشركة', originsText: 'https://www.example.com', connectionId: null, visitorLimit: '5', rateLimit: '60', ...patch,
})

const site = IntegrationSiteSchema.parse({
  id: 7, company_id: 1, name: 'موقع الشركة', active: true, revision: 3, created_at: '2030-01-10T09:00:00Z',
  human_check_connection: { id: 9, label: 'تحقق', site_key: '0x4AAA' }, visitor_limit_per_minute: 5,
  key: { prefix: 'Zx8yW7vU6tSr', allowed_origins: ['https://www.example.com'], rate_limit_per_minute: 60, last_used_at: null, rotated_at: null },
  components: [{ key: 'crm.lead_form', enabled: true, values: { crm_form_ids: [{ id: 1, name: 'default', intake_id: { id: 4, name: 'Main' } }] } }],
})

const definition: IntegrationSiteComponentDefinition = {
  key: 'crm.lead_form', owner: 'liwan_crm', scopes: ['crm.leads.create'], manage_capability: 'crm.settings.manage', label: 'integrations.sites.component.crm.lead_form.label', can_manage: true,
  fields: [{ name: 'crm_form_ids', type: 'rows', label: 'forms', required: true, columns: [
    { name: 'name', type: 'text', label: 'name', required: true },
    { name: 'intake_id', type: 'relation', label: 'intake', required: true },
  ] }],
}

describe('siteCreateBodyFor', () => {
  it('builds a create body with parsed origins and the default limits', () => {
    expect(siteCreateBodyFor(draft({ ...siteDraftOf(), name: 'موقع', originsText: 'https://a.example.com\nhttps://a.example.com, https://b.example.com' }))).toEqual({
      body: { name: 'موقع', allowed_origins: ['https://a.example.com', 'https://b.example.com'], human_check_connection_id: null, visitor_limit_per_minute: 5, rate_limit_per_minute: 60 },
    })
  })

  it('names the field of a bad origin, of 21 origins and of a visitor limit of 61', () => {
    expect(siteCreateBodyFor(draft({ originsText: 'http://a.example.com/x' }))).toEqual({ errors: { allowed_origins: 'originInvalid' } })
    expect(siteCreateBodyFor(draft({ originsText: Array.from({ length: 21 }, (_, i) => `https://a${i}.example.com`).join('\n') }))).toEqual({ errors: { allowed_origins: 'originsMax' } })
    expect(siteCreateBodyFor(draft({ originsText: ' ' }))).toEqual({ errors: { allowed_origins: 'originsRequired' } })
    expect(siteCreateBodyFor(draft({ visitorLimit: '61' }))).toEqual({ errors: { visitor_limit_per_minute: 'visitorLimitRange' } })
    expect(siteCreateBodyFor(draft({ name: ' ', rateLimit: '601' }))).toEqual({ errors: { name: 'required', rate_limit_per_minute: 'rateLimitRange' } })
  })
})

describe('siteUpdateBodyFor', () => {
  it('sends only what changed, with the revision, and null when nothing did', () => {
    expect(siteUpdateBodyFor(site, siteDraftOf(site), [definition])).toEqual({ body: null })
    expect(siteUpdateBodyFor(site, { ...siteDraftOf(site), visitorLimit: '10', connectionId: 5 }, [definition])).toEqual({ body: { revision: 3, visitor_limit_per_minute: 10, human_check_connection_id: 5 } })
    expect(siteUpdateBodyFor(site, { ...siteDraftOf(site), visitorLimit: '' }, [definition])).toEqual({ errors: { visitor_limit_per_minute: 'visitorLimitRange' } })
  })

  it('keeps the account of the human check while a component that takes data from visitors is on', () => {
    const cleared = { ...siteDraftOf(site), connectionId: null }
    expect(siteUpdateBodyFor(site, cleared, [definition])).toEqual({ errors: { human_check_connection_id: 'connectionInUse' } })
    expect(siteUpdateBodyFor(site, { ...cleared, visitorLimit: '' }, [definition])).toEqual({ errors: { human_check_connection_id: 'connectionInUse', visitor_limit_per_minute: 'visitorLimitRange' } })
    expect(siteUpdateBodyFor(site, cleared, [{ ...definition, scopes: ['crm.leads.read'] }])).toEqual({ body: { revision: 3, human_check_connection_id: null } })
    expect(siteUpdateBodyFor({ ...site, components: [] }, cleared, [definition])).toEqual({ body: { revision: 3, human_check_connection_id: null } })
  })
})

describe('componentUpdateBodyFor', () => {
  it('reads a site value into a draft', () => {
    expect(componentDraftOf(definition, site.components[0])).toEqual({ enabled: true, values: { crm_form_ids: [{ name: 'default', intake_id: 4 }] } })
    expect(componentDraftOf(definition)).toEqual({ enabled: false, values: { crm_form_ids: [] } })
  })

  it('turns a rows draft into column values with relation ids', () => {
    expect(componentUpdateBodyFor(site, definition, { enabled: true, values: { crm_form_ids: [{ name: ' pricing ', intake_id: 5 }] } })).toEqual({
      body: { revision: 3, enabled: true, values: { crm_form_ids: [{ name: 'pricing', intake_id: 5 }] } },
    })
  })

  it('needs the required fields and columns of a component being switched on only', () => {
    expect(componentUpdateBodyFor(site, definition, { enabled: true, values: { crm_form_ids: [] } })).toEqual({ errors: { crm_form_ids: 'required' } })
    expect(componentUpdateBodyFor(site, definition, { enabled: true, values: { crm_form_ids: [{ name: 'a', intake_id: null }] } })).toEqual({ errors: { crm_form_ids: 'columnRequired' } })
    expect(componentUpdateBodyFor(site, definition, { enabled: false, values: { crm_form_ids: [] } })).toEqual({ body: { revision: 3, enabled: false } })
  })

  it('refuses two rows of one name, and a name column of another type is no name', () => {
    const twice = { enabled: true, values: { crm_form_ids: [{ name: 'contact', intake_id: 4 }, { name: 'contact ', intake_id: 5 }] } }
    expect(componentUpdateBodyFor(site, definition, twice)).toEqual({ errors: { crm_form_ids: 'nameRepeated' } })
    const counted = { ...definition, fields: definition.fields.map(field => ({ ...field, columns: field.columns!.map(column => ({ ...column, type: column.name === 'name' ? 'integer' as const : column.type })) })) }
    expect(componentUpdateBodyFor(site, counted, { enabled: true, values: { crm_form_ids: [{ name: '1', intake_id: 4 }, { name: '1', intake_id: 5 }] } })).toHaveProperty('body')
  })

  it('needs the human check of the site before a component that takes data from visitors is on', () => {
    const unchecked = { ...site, human_check_connection: null }
    const draft = componentDraftOf(definition, site.components[0])
    expect(componentUpdateBodyFor(unchecked, definition, draft)).toEqual({ errors: { human_check_connection_id: 'connectionRequired' } })
    expect(componentUpdateBodyFor(unchecked, { ...definition, scopes: ['crm.leads.read'] }, draft)).toHaveProperty('body')
    expect(componentUpdateBodyFor(unchecked, definition, { ...draft, enabled: false })).toHaveProperty('body')
  })

  it('writes integers as numbers and refuses a fraction', () => {
    const plain = { ...definition, fields: [{ name: 'days', type: 'integer' as const, label: 'days', required: false }] }
    expect(componentUpdateBodyFor(site, plain, { enabled: true, values: { days: '3' } })).toEqual({ body: { revision: 3, enabled: true, values: { days: 3 } } })
    expect(componentUpdateBodyFor(site, plain, { enabled: true, values: { days: '1.5' } })).toEqual({ errors: { days: 'integer' } })
  })
})

describe('site presentation helpers', () => {
  it('shows a label key as text when the locale has it and as the key when not', () => {
    const t = (key: string) => (key === 'known' ? 'نص' : key)
    expect(siteLabel('known', t, key => key === 'known')).toBe('نص')
    expect(siteLabel('unknown.key', t, () => false)).toBe('unknown.key')
  })

  it('gives a field the hint of the locale, and none when there is none', () => {
    const known = 'integrations.sites.componentHint.crm.lead_form.crm_form_ids.name'
    expect(siteFieldHint('crm.lead_form', 'crm_form_ids.name', () => 'قاعدة', key => key === known)).toBe('قاعدة')
    expect(siteFieldHint('crm.lead_form', 'crm_form_ids.intake_id', () => 'قاعدة', key => key === known)).toBeUndefined()
  })

  it('reads only the conflict of the site as a stale record', () => {
    expect(isStaleSite(new ApiError(409, 'conflict', 'x'))).toBe(true)
    expect(isStaleSite(new ApiError(409, 'request_context_changed', 'x'))).toBe(false)
    expect(isStaleSite(new ApiError(422, 'conflict', 'x'))).toBe(false)
  })

  it('puts the origin and the Turnstile site key in the snippet and never a key value', () => {
    const snippet = integrationSiteSnippet({ origin: 'https://os.example.com', siteKey: '0x4AAA' })
    expect(snippet).toContain('https://os.example.com/api/v1/integration')
    expect(snippet).toContain('0x4AAA')
    expect(snippet).not.toMatch(/liwan_pk_[A-Za-z0-9_-]/)
    expect(integrationSiteSnippet({ origin: 'https://os.example.com', siteKey: null })).not.toContain('TURNSTILE')
  })

  it('masks the site key prefix to four characters', () => expect(integrationSiteKeyPrefixLabel('Zx8yW7vU6tSr')).toBe('liwan_pk_Zx8y…'))

  it('offers the connected accounts of human check providers only', () => {
    expect(humanCheckConnections([...connections.items, turnstile], [...providers.items, turnstileProvider]).map(item => item.id)).toEqual([turnstile.id])
    expect(humanCheckConnections([{ ...turnstile, state: 'error' }], [turnstileProvider])).toEqual([])
  })
})

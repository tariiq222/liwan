import { describe, expect, it } from 'vitest'
import {
  INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT,
  IntegrationSiteComponentDefinitionListSchema,
  IntegrationSiteComponentUpdateSchema,
  IntegrationSiteCreateSchema,
  IntegrationSiteFieldSchema,
  IntegrationSiteListSchema,
  IntegrationSiteOptionListSchema,
  IntegrationSiteSchema,
  IntegrationSiteUpdateSchema,
  IntegrationSiteWithValueSchema,
} from '../index'

const SITE = {
  id: 3, company_id: 1, name: 'موقع الشركة', active: true, revision: 1, created_at: '2027-01-01T09:00:00Z',
  human_check_connection: { id: 4, label: 'Turnstile', site_key: '0x4AAAA' }, visitor_limit_per_minute: 5,
  key: { prefix: 'AAAAAAAAAAAA', allowed_origins: ['https://www.example.com'], rate_limit_per_minute: 60, last_used_at: null, rotated_at: null },
  components: [{
    key: 'crm.lead_form', enabled: true,
    values: {
      crm_form_ids: [{ id: 1, name: 'default', intake_id: { id: 2, name: 'نموذج الموقع' } }],
      tag_ids: [{ id: 1, name: 'ساخن' }], team_id: { id: 5, name: 'المبيعات' }, note: null,
    },
  }],
}

describe('website contracts', () => {
  it('parses a site with a rows value and refuses an unknown key', () => {
    expect(IntegrationSiteSchema.parse(SITE)).toEqual(SITE)
    expect(IntegrationSiteListSchema.parse({ items: [SITE], total: 1 }).total).toBe(1)
    expect(IntegrationSiteWithValueSchema.parse({ site: SITE, value: `liwan_pk_${'A'.repeat(43)}` }).site.id).toBe(3)
    expect(IntegrationSiteWithValueSchema.safeParse({ site: SITE, value: `liwan_sk_${'A'.repeat(43)}` }).success).toBe(false)
    expect(IntegrationSiteSchema.safeParse({ ...SITE, extra: 1 }).success).toBe(false)
    expect(IntegrationSiteSchema.safeParse({ ...SITE, key: { ...SITE.key, value: 'x' } }).success).toBe(false)
    expect(IntegrationSiteSchema.safeParse({ ...SITE, components: [{ ...SITE.components[0], extra: 1 }] }).success).toBe(false)
  })

  it('defaults the visitor limit to 5 and refuses 0, 61 and 21 origins', () => {
    const create = { name: 'موقع', allowed_origins: ['https://www.example.com'] }
    expect(INTEGRATION_SITE_VISITOR_LIMIT_DEFAULT).toBe(5)
    expect(IntegrationSiteCreateSchema.parse(create))
      .toEqual({ ...create, human_check_connection_id: null, visitor_limit_per_minute: 5, rate_limit_per_minute: 60 })
    for (const bad of [
      { visitor_limit_per_minute: 0 }, { visitor_limit_per_minute: 61 }, { rate_limit_per_minute: 601 },
      { allowed_origins: [] }, { allowed_origins: Array(21).fill('https://a.example.com') },
    ]) expect(IntegrationSiteCreateSchema.safeParse({ ...create, ...bad }).success).toBe(false)
  })

  it('refuses an origin with a path, a wildcard or http', () => {
    for (const origin of ['https://www.example.com/form', 'https://*.example.com', 'http://www.example.com', 'https://WWW.example.com', 'https://www.example.com/']) {
      expect(IntegrationSiteCreateSchema.safeParse({ name: 'x', allowed_origins: [origin] }).success).toBe(false)
    }
    expect(IntegrationSiteCreateSchema.safeParse({ name: 'x', allowed_origins: ['https://www.example.com:8443'] }).success).toBe(true)
  })

  it('needs a revision and one more field on update', () => {
    expect(IntegrationSiteUpdateSchema.parse({ revision: 2, active: false })).toEqual({ revision: 2, active: false })
    expect(IntegrationSiteUpdateSchema.parse({ revision: 2, human_check_connection_id: null })).toEqual({ revision: 2, human_check_connection_id: null })
    expect(IntegrationSiteUpdateSchema.safeParse({ revision: 2 }).success).toBe(false)
    expect(IntegrationSiteUpdateSchema.safeParse({ active: false }).success).toBe(false)
    expect(IntegrationSiteComponentUpdateSchema.parse({
      revision: 2, enabled: true, values: { crm_form_ids: [{ name: 'default', intake_id: 2 }], tag_ids: [1, 2] },
    }).enabled).toBe(true)
    expect(IntegrationSiteComponentUpdateSchema.safeParse({ revision: 2, enabled: false }).success).toBe(true)
    expect(IntegrationSiteComponentUpdateSchema.safeParse({ enabled: true }).success).toBe(false)
    expect(IntegrationSiteComponentUpdateSchema.safeParse({ revision: 2, enabled: true, values: { team_id: { id: 5, name: 'x' } } }).success).toBe(false)
  })

  it('has columns on rows, on rows only, and never a rows column', () => {
    const column = { name: 'intake_id', type: 'relation', label: 'crm.sites.intake', required: true }
    const rows = { name: 'crm_form_ids', type: 'rows', label: 'crm.sites.forms', required: false, columns: [column] }
    expect(IntegrationSiteFieldSchema.parse(rows)).toEqual(rows)
    expect(IntegrationSiteFieldSchema.safeParse({ ...column, columns: [column] }).success).toBe(false)
    const { columns: _columns, ...bare } = rows
    expect(IntegrationSiteFieldSchema.safeParse(bare).success).toBe(false)
    expect(IntegrationSiteFieldSchema.safeParse({ ...rows, columns: [] }).success).toBe(false)
    for (const type of ['rows', 'relations']) {
      expect(IntegrationSiteFieldSchema.safeParse({ ...rows, columns: [{ ...column, type }] }).success).toBe(false)
    }
    const definition = {
      key: 'crm.lead_form', owner: 'liwan_crm', scopes: ['crm.leads.create'], manage_capability: 'crm.settings.manage',
      label: 'crm.sites.leadForm', fields: [rows], can_manage: true,
    }
    expect(IntegrationSiteComponentDefinitionListSchema.parse({ items: [definition], total: 1 }).items).toEqual([definition])
    const options = { items: [{ id: 2, name: 'نموذج الموقع' }, { id: 'default', name: 'الافتراضي' }], total: 2 }
    expect(IntegrationSiteOptionListSchema.parse(options)).toEqual(options)
  })
})

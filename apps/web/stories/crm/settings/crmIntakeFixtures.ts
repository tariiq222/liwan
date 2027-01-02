import { CrmIntakeListSchema, CrmIntakeSchema, IntegrationSiteListSchema } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'
import { me } from '../../fixtures/pmo'
import { companySite } from '../../settings/integrationFixtures'

export const serverIntake = CrmIntakeSchema.parse({
  id: 3, name: 'طلبات نظام المبيعات', active: true, mode: 'server', source_id: 1, source_name: 'موقع الشركة', source_code: 'website',
  team_id: null, team_name: null, user_id: null, user_name: null, tag_ids: [], tags: [], dedup: 'email_or_phone', business_email_only: false, allow_sales_requests: false, submission_purpose: 'any',
  rate_limit_per_minute: 60, revision: 1,
})

export const webFormIntake = CrmIntakeSchema.parse({
  id: 4, name: 'نموذج الموقع', active: true, mode: 'web_form', source_id: 1, source_name: 'موقع الشركة', source_code: 'website',
  team_id: 2, team_name: 'فريق الاستقبال', user_id: 9, user_name: 'سارة القحطاني', tag_ids: [5], tags: [{ id: 5, name: 'ساخن' }], dedup: 'email', business_email_only: true, allow_sales_requests: false, submission_purpose: 'any',
  rate_limit_per_minute: 60, revision: 2,
})

export const stoppedIntake = CrmIntakeSchema.parse({ ...serverIntake, id: 6, name: 'قناة قديمة', active: false })

export const intakeList = CrmIntakeListSchema.parse({ items: [webFormIntake, serverIntake, stoppedIntake], total: 3 })

const PLAN = ['crm.enabled', 'integrations.enabled']
const settingsReader = (capabilities: string[], features = [...PLAN, 'integrations.sites']) => http.get('/api/v1/me', () => HttpResponse.json({
  ...me, capabilities, entitlements: Object.fromEntries(features.map(feature => [feature, true])),
}))
/** A reader of the CRM settings who may not read the integrations. */
export const crmSettingsOnly = settingsReader(['crm.settings.read'])
/** A plan without websites. */
export const crmWithoutSites = settingsReader(['crm.settings.read', 'integrations.read', 'integrations.manage'], PLAN)

/** A holder of the settings and integration keys capabilities; `manage` false leaves reading only. */
export const crmSettingsAccess = (manage = true) =>
  settingsReader(['crm.settings.read', 'integrations.read', ...(manage ? ['crm.settings.manage', 'integrations.manage'] : [])])

const leadForms = (...names: string[]) => [{
  key: 'crm.lead_form', enabled: true,
  values: { crm_form_ids: names.map((name, index) => ({ id: index + 1, name, intake_id: { id: webFormIntake.id, name: webFormIntake.name } })) },
}]
const switchedOff = leadForms('landing').map(component => ({ ...component, enabled: false }))

/** Two forms of one website send to the web-form intake. */
export const intakeSites = IntegrationSiteListSchema.parse({ items: [{ ...companySite, components: leadForms('default', 'landing') }], total: 1 })

/** The same website before a Turnstile account is chosen on it. */
export const uncheckedIntakeSites = IntegrationSiteListSchema.parse({ items: [{ ...companySite, human_check_connection: null, components: leadForms('default') }], total: 1 })

/** A paused website and one whose lead form is switched off: both still lead to the web-form intake and send nothing. */
export const pausedIntakeSites = IntegrationSiteListSchema.parse({
  items: [{ ...companySite, active: false, components: leadForms('default') }, { ...companySite, id: 8, name: 'صفحة الحملة', components: switchedOff }],
  total: 2,
})

export const crmSources = http.get('/api/v1/crm/sources', () => HttpResponse.json({
  items: [{ id: 1, name: 'موقع الشركة', active: true }, { id: 2, name: 'معرض', active: true }, { id: 3, name: 'قديم', active: false }],
  total: 3,
}))

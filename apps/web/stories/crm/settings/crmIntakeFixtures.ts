import { CrmIntakeListSchema, CrmIntakeSchema } from '@liwan/contracts'
import { http, HttpResponse } from 'msw'
import { me } from '../../fixtures/pmo'

export const serverIntake = CrmIntakeSchema.parse({
  id: 3, name: 'طلبات نظام المبيعات', active: true, mode: 'server', source_id: 1, source_name: 'موقع الشركة', source_code: 'website',
  team_id: null, team_name: null, user_id: null, user_name: null, tag_ids: [], tags: [], dedup: 'email_or_phone', business_email_only: false, allow_sales_requests: false, submission_purpose: 'any',
  human_check: 'off', human_check_available: false, turnstile_site_key: null, rate_limit_per_minute: 60, per_client_limit_per_minute: 5, revision: 1,
})

export const webFormIntake = CrmIntakeSchema.parse({
  id: 4, name: 'نموذج الموقع', active: true, mode: 'web_form', source_id: 1, source_name: 'موقع الشركة', source_code: 'website',
  team_id: 2, team_name: 'فريق الاستقبال', user_id: 9, user_name: 'سارة القحطاني', tag_ids: [5], tags: [{ id: 5, name: 'ساخن' }], dedup: 'email', business_email_only: true, allow_sales_requests: false, submission_purpose: 'any',
  human_check: 'turnstile', human_check_available: true, turnstile_site_key: '0x4AAAAAAAxxxxxxxxxxxxx', rate_limit_per_minute: 60, per_client_limit_per_minute: 5, revision: 2,
})

export const noTurnstileIntake = CrmIntakeSchema.parse({ ...webFormIntake, id: 5, name: 'نموذج بلا Turnstile', human_check_available: false, turnstile_site_key: null })

export const stoppedIntake = CrmIntakeSchema.parse({ ...serverIntake, id: 6, name: 'قناة قديمة', active: false })

export const intakeList = CrmIntakeListSchema.parse({ items: [webFormIntake, serverIntake, stoppedIntake], total: 3 })

/** A holder of the settings and integration keys capabilities; `manage` false leaves reading only. */
export const crmSettingsAccess = (manage = true) => http.get('/api/v1/me', () => HttpResponse.json({
  ...me,
  capabilities: ['crm.settings.read', 'integrations.read', ...(manage ? ['crm.settings.manage', 'integrations.manage'] : [])],
}))

export const crmSources = http.get('/api/v1/crm/sources', () => HttpResponse.json({
  items: [{ id: 1, name: 'موقع الشركة', active: true }, { id: 2, name: 'معرض', active: true }, { id: 3, name: 'قديم', active: false }],
  total: 3,
}))

import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { CrmOpportunitySchema, type CrmSalesRequest } from '@liwan/contracts'
import { loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { crmPreviewData } from '../../../e2e/crm-ui-preview-data.mjs'
import * as crmOpportunity from '../../utils/crmOpportunity'
import * as crmBoardMove from '../../utils/crmBoardMove'
import * as crmOrderGate from '../../utils/crmOrderGate'
import * as crmErrors from '../../utils/crmErrors'
import * as crmCallResult from '../../utils/crmCallResult'
import * as customerConflict from '../../composables/customers/useCustomerConflict'
import * as recordListOrigin from '../../utils/recordListOrigin'
import * as api from '../../composables/useApi'
import * as formatDate from '@liwan/ui/app/utils/formatDate'
import * as followUpTask from '@liwan/ui/app/utils/followUpTask'
import * as pageHeaderTag from '@liwan/ui/app/utils/pageHeaderTag'
import ar from '../../../i18n/locales/ar/crm.json'
import en from '../../../i18n/locales/en/crm.json'

const file = resolve(import.meta.dirname, '../crm/opportunities/[id].vue')
const emptyComponent = { __esModule: true, default: Vue.defineComponent({ setup: () => () => null }) }
const recordPage = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('main', slots.aside?.()) })
const none = () => ({ data: Vue.ref(null), error: Vue.ref(null), isPending: Vue.ref(false), read: Vue.ref(false), write: Vue.ref(false), items: Vue.ref([]), hasNextPage: Vue.ref(false), isFetchingNextPage: Vue.ref(false) })

async function render(locale: 'ar' | 'en', company_name: string, tags: { id: number; name: string }[], sales_requests: CrmSalesRequest[] = [], sales_hot = false) {
  const record = CrmOpportunitySchema.parse({ ...crmPreviewData('/api/v1/crm/opportunities/1', new URL('http://mock.test')), company_name, tags, sales_requests, sales_hot })
  const messages = Object.fromEntries(Object.entries((locale === 'ar' ? ar : en).crm.opportunities.record).map(([key, value]) => [`crm.opportunities.record.${key}`, value]))
  const modules = Object.fromEntries([
    'CustomerConflictStep', 'CustomerLinkBlock',
  ].map(name => [`@/components/customers/${name}.vue`, emptyComponent]))
  for (const name of ['CrmOpportunityCallForm', 'CrmOpportunityCallLog', 'CrmOpportunityContactForm', 'CrmOpportunityConversations', 'CrmOpportunityMeetings', 'CrmOpportunityOrders', 'CrmOpportunityLostForm', 'CrmOpportunitySaleForm', 'CrmOpportunityTasks', 'CrmSourceChip', 'LeadReferences', 'CrmSalesRequestDetails']) modules[`@/components/crm/opportunity/${name}.vue`] = emptyComponent
  modules['@/components/crm/opportunity/CrmSalesRequestDetails.vue'] = { __esModule: true, default: loadShared(resolve(import.meta.dirname, '../../components/crm/opportunity/CrmSalesRequestDetails.vue'), { stubs: { SharedPropertiesPanel: loadShared('PropertiesPanel'), SharedPropertyRow: loadShared('PropertyRow') } }) }
  return renderShared(file, {}, {}, {
    messages,
    stubs: {
      ...Object.fromEntries(['SharedForbiddenState', 'SharedRowActions', 'USelect', 'UInputNumber', 'SharedPersonPicker', 'UPopover', 'SharedMetricTile', 'SharedRecordHero', 'SharedUnsavedChanges', 'SharedRecordSection', 'SharedFormActions'].map(name => [name, emptyComponent.default])),
      SharedRecordPage: sales_requests.length ? Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('main', [slots.summary?.(), slots.default?.(), slots.aside?.()]) }) : recordPage,
      ...(sales_requests.length ? { SharedRecordHero: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.meta?.()) }), SharedRecordSection: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('section', slots.default?.()) }) } : {}),
      SharedPropertiesPanel: loadShared('PropertiesPanel'),
      SharedPropertyRow: loadShared('PropertyRow'),
      SharedCustomFieldRows: emptyComponent.default,
    },
    globals: {
      definePageMeta: () => {},
      useRoute: () => ({ params: { id: '1' }, query: {}, hash: '', path: '/crm/opportunities/1' }),
      useRouter: () => ({ resolve: () => ({ fullPath: '/crm/opportunities' }) }),
      useI18n: () => ({ t: (key: string) => messages[key] ?? key, locale: Vue.ref(locale) }),
      useAccess: () => ({ can: (key: string) => key === 'crm.leads.read' }),
      useMe: () => ({ me: Vue.ref({ id: 2 }) }), useToast: () => ({ add: () => {} }),
      useRecordListPaths: () => Vue.ref([]),
    },
    modules: {
      ...modules,
      '@liwan/ui/app/utils/formatDate': formatDate,
      '@liwan/ui/app/utils/followUpTask': followUpTask,
      '@liwan/ui/app/utils/pageHeaderTag': pageHeaderTag,
      '@/composables/customers/useCustomerConflict': customerConflict,
      '@/composables/crm/useCrmLists': Object.fromEntries(['useCrmLostReasonChoices', 'useCrmOutcomeChoices', 'useCrmPackageChoices', 'useCrmSourceChoices', 'useCrmStageChoices'].map(name => [name, none])),
      '@/composables/crm/useOpportunityBridges': Object.fromEntries(['useOpportunityConversationAccess', 'useOpportunityConversations', 'useCreateOpportunityMeeting', 'useCreateOpportunityOrder', 'useCreateOpportunityTask', 'useOpportunityMeetingAccess', 'useOpportunityMeetings', 'useOpportunityOrderAccess', 'useOpportunityOrders', 'useOpportunityTaskAccess', 'useOpportunityTasks'].map(name => [name, name === 'useOpportunityConversationAccess' ? () => Vue.ref(false) : none])),
      '@/composables/crm/useCrmTerms': { useCrmTerms: () => ({ term: () => '' }) },
      '@/composables/crm/useOpportunities': {
        useCrmOpportunity: () => ({ ...none(), data: Vue.ref(record), isSuccess: Vue.ref(true) }),
        useCrmCalls: none, useCrmOpportunityActions: () => ({}), useCrmOpportunityOpening: () => {},
      },
      '@/utils/recordListOrigin': recordListOrigin, '@/utils/crmErrors': crmErrors,
      '@/utils/crmCallResult': crmCallResult, '@/utils/crmOrderGate': crmOrderGate,
      '@/utils/crmBoardMove': crmBoardMove, '@/utils/crmOpportunity': crmOpportunity,
      '@/composables/useApi': api,
    },
  })
}

// Removing either property from the real route loses visitor-provided details even for read-only CRM staff.
describe('opportunity visitor details on the record route', () => {
  for (const [locale, companyLabel, tagsLabel] of [['ar', 'المنشأة', 'الوسوم'], ['en', 'Organization', 'Tags']] as const) {
    it(`shows the explicit organization and all tags in ${locale} without a customer link`, async () => {
      const html = await render(locale, 'شركة آفاق / Afaq', [{ id: 7, name: 'طلب عرض سعر' }, { id: 9, name: 'Website' }])
      expect(html).toContain(companyLabel)
      expect(html).toContain('شركة آفاق / Afaq')
      expect(html).toContain(tagsLabel)
      expect(html).toContain('طلب عرض سعر')
      expect(html).toContain('Website')
      expect(html).not.toContain('data-testid="crm-customer"')
      expect(html).not.toContain('href=')
    })

    it(`omits empty organization and tag labels in ${locale}`, async () => {
      const html = await render(locale, '', [])
      expect(html).not.toContain(companyLabel)
      expect(html).not.toContain(tagsLabel)
      expect(html).not.toContain('crm-company-name')
      expect(html).not.toContain('crm-tags')
    })
  }
})


it('shows quote and alternate contact without replacing the original registration identity', async () => {
  const html = await render('ar', '', [], [{
    id: 1, request_id: '550e8400-e29b-41d4-a716-446655440000', kind: 'quote', state: 'linked',
    registration_name: 'Original Visitor', registration_email: 'original@example.com', registration_phone: '+966501234567',
    registration_company: 'Original Company', company: 'Requested Company', activity: 'Retail Activity', contact: 'alternate',
    contact_name: 'Alternate Person', contact_mobile: '+447700900123', created_at: '2026-12-29T12:00:00Z',
  }])
  for (const value of ['Original Visitor', 'original@example.com', '+966501234567', 'Original Company', 'Requested Company', 'Retail Activity', 'Alternate Person', '+447700900123']) expect(html).toContain(value)
})

it('calls the active alternate contact from the primary follow-up and returns to original after handling', async () => {
  const quote: CrmSalesRequest = {
    id: 1, request_id: '550e8400-e29b-41d4-a716-446655440000', kind: 'quote', state: 'linked',
    registration_name: 'Visitor', registration_email: 'original@example.com', registration_phone: '+966501234567',
    registration_company: 'Original Company', company: 'Requested Company', activity: 'Retail', contact: 'alternate',
    contact_name: 'Alternate Person', contact_mobile: '+447700900123', created_at: '2026-12-29T12:00:00Z',
  }
  const active = await render('ar', '', [], [quote], true)
  expect(active).toMatch(/href="tel:\+447700900123"[^>]+data-testid="crm-phone"/)
  expect(active).toContain('Alternate Person')
  const handled = await render('ar', '', [], [quote], false)
  expect(handled).not.toMatch(/href="tel:\+447700900123"[^>]+data-testid="crm-phone"/)
  expect(handled).toContain('data-testid="crm-phone"')
  const redacted = await render('ar', '', [], [{ ...quote, contact_name: null, contact_mobile: null }], true)
  expect(redacted).not.toContain('data-testid="crm-phone"')
})

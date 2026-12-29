import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { opportunities } from '../../../../../stories/crm/opportunity/crmOpportunityFixtures'
import * as opportunity from '../../../../utils/crmOpportunity'

const empty = Vue.defineComponent({ setup: () => () => null })
const pass = Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const link = Vue.defineComponent({ props: ['to'], setup: (props, { slots }) => () => Vue.h('a', { href: typeof props.to === 'string' ? props.to : props.to?.path }, slots.default?.()) })
const button = Vue.defineComponent({ props: ['phone'], setup: props => () => Vue.h('a', { href: `tel:${props.phone}` }, 'Call') })
const table = Vue.defineComponent({ props: ['rows'], setup: (props, { slots }) => () => Vue.h('div', (props.rows as object[]).flatMap(row => [slots['phone-cell']?.({ row: { original: row } }), slots['mobile-row']?.({ row })])) })
const choice = () => ({ data: Vue.ref({ items: [] }), isLoading: Vue.ref(false) })

async function render(sales_hot: boolean, phone?: string) {
  const item = { ...opportunities[0]!, sales_hot, sales_requests: [], ...(phone === undefined ? {} : { phone }) }
  const html = await renderShared(resolve(import.meta.dirname, '../CrmOpportunityList.vue'), {}, {}, {
    stubs: { SharedListCard: pass, SharedDataTable: table, NuxtLink: link, SharedStatusBadge: empty },
    globals: {
      useRoute: () => ({ hash: '' }), useAccess: () => ({ can: () => true }),
      useMe: () => ({ me: Vue.ref({ id: 3, tz: 'UTC' }) }), useToast: () => ({ add() {} }), useState: (_key: string, initial: () => number) => Vue.ref(initial()),
    },
    modules: {
      '@liwan/ui/app/utils/formatDate': { formatDateTime: () => '' },
      './CrmCallButton.vue': { __esModule: true, default: button },
      './CrmOpportunityBoard.vue': { __esModule: true, default: empty },
      './CrmOpportunityMoveSheet.vue': { __esModule: true, default: empty },
      './CrmSourceChip.vue': { __esModule: true, default: empty },
      '@/composables/crm/useCrmBoardMove': { useCrmBoardMove: () => ({}) },
      '@/composables/crm/useOpportunities': {
        useCrmOpportunities: () => ({ data: Vue.ref({ items: [item], total: 1 }), error: Vue.ref(null), isPending: Vue.ref(false), isPlaceholderData: Vue.ref(false) }), useCrmOpportunityActions: () => ({}),
      },
      '@/composables/crm/useCrmLists': Object.fromEntries(['useCrmLostReasonChoices', 'useCrmPackageChoices', 'useCrmSourceChoices', 'useCrmStageChoices'].map(name => [name, choice])),
      '@/composables/crm/useCrmTerms': { useCrmTerms: () => ({ term: () => 'Opportunity' }) },
      '@/composables/useRouteListFilters': { useRouteListFilters: () => ({ hydrated: Vue.ref(true), filterQuery: Vue.ref({}), page: Vue.ref(1), search: Vue.ref(''), update() {} }) },
      '@/utils/crmBoardMove': { canWorkOpportunity: () => false },
      '@/utils/crmOpportunity': opportunity,
    },
  })
  return { html, item }
}

describe('hot contact links on desktop and mobile opportunity lists', () => {
  it('opens detail without dialing or loading request contact history for hot leads', async () => {
    const { html, item } = await render(true)
    expect(html).not.toContain('tel:')
    expect(html).toContain(`/crm/opportunities/${item.id}`)
    expect(html).toContain('crm.salesRequest.openContact')
  })
  it('does not offer a dial link after the contact phone was erased', async () => {
    expect((await render(false, '')).html).not.toContain('tel:')
  })
  it('keeps normal quick calls for non-hot leads', async () => {
    const { html, item } = await render(false)
    expect(html).toContain(`tel:${item.phone}`)
  })
})

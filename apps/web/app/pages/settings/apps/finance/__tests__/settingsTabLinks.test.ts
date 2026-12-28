import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createSSRApp, defineComponent, h, ref, watch, type Component } from 'vue'
import { renderToString } from 'vue/server-renderer'
import { ApiError } from '../../../../../composables/useApi'
import { FINANCE_SETUP_TARGETS } from '../../../../../composables/finance/financeSetupSteps'
import { FISCAL_SETUP_TO } from '../../../../../components/finance/currency/currencyModel'
import { modeErrorLink } from '../../../../../components/finance/governance/zatcaModeSwitch'
import { settingsActiveGroup } from '../../../../../composables/nav/settingsSections'
import { ZATCA_SETTINGS_HREF } from '../../../../../modules/finance/bell'
import manifest from '../../../../../modules/finance/manifest'
import ApprovalEdit from '../approvals/[kind]/edit.vue'
import AccountNew from '../analytic-accounts/new.vue'
import AccountEdit from '../analytic-accounts/[id]/edit.vue'
import PlanNew from '../analytic-plans/new.vue'
import PlanEdit from '../analytic-plans/[id]/edit.vue'

// The server never sees the hash, so a link whose `?tab=` is not the card's real tab renders the first tab and then
// flips after hydration. Every link to a finance settings card must name the tab the card sits on.
const { query, saves } = vi.hoisted(() => ({
  query: () => ({ data: { value: null }, error: { value: null }, isPending: { value: false }, refetch: () => {} }),
  saves: () => ({ mutateAsync: async () => {} }),
}))
vi.mock('@liwan/ui/app/utils/safeReturnTo', () => import('../../../../../../../../packages/ui/app/utils/safeReturnTo'))
vi.mock('@/composables/useApi', () => import('../../../../../composables/useApi'))
vi.mock('@/composables/finance/useFinanceAnalytic', () => ({ useFinanceAnalyticPlans: query, useFinanceAnalyticPlan: query, useFinanceAnalyticAccount: query }))
vi.mock('@/composables/finance/useFinanceApprovals', () => ({
  useFinanceApprovalProcessBinding: query, useFinanceApprovalProcessEditor: query, useFinanceApprovalResolvers: query,
  useSaveFinanceApprovalProcessEditor: saves,
}))
vi.mock('@/components/finance/settings/FinanceApprovalProcessForm.vue', () => ({ default: {} }))
vi.mock('@/components/finance/analytic/AnalyticAccountEditor.vue', () => ({ default: {} }))
vi.mock('@/components/finance/analytic/AnalyticAccountsSection.vue', () => ({ default: {} }))
vi.mock('@/components/finance/analytic/AnalyticPlanEditor.vue', () => ({ default: {} }))
vi.mock('@/components/finance/analytic/AnalyticPlansSection.vue', () => ({ default: {} }))
vi.mock('@/components/finance/analytic/analyticAccess', () => ({ canWritePlan: () => true, mustChooseParent: () => false }))

afterEach(() => vi.unstubAllGlobals())

/** The `back-to` address a page hands to its header or create panel. */
async function backTo(page: Component): Promise<string> {
  for (const [name, value] of Object.entries({
    ref, computed, watch,
    useRoute: () => ({ params: { kind: 'vendor_bill', id: '1' }, query: {} }),
    useRouter: () => ({ push: () => {}, replace: () => {} }),
    useI18n: () => ({ t: (key: string) => key }),
    useAccess: () => ({ can: () => true }),
    useHydrated: () => ref(true),
    useMe: () => ({ me: ref({ company: { id: 1 } }) }),
    navigateTo: () => {},
  })) vi.stubGlobal(name, value)
  const found: string[] = []
  const app = createSSRApp(page)
  const takesBack = defineComponent({ props: { backTo: { type: String, default: '' } }, setup: (props) => { found.push(props.backTo); return () => h('div') } })
  const pass = defineComponent({ setup: (_, { slots }) => () => h('div', slots.default?.()) })
  app.component('SharedPageHeader', takesBack).component('SharedCreatePanel', takesBack)
  for (const name of ['SharedPageContainer', 'SharedSettingsPage', 'SharedPageState', 'SharedForbiddenState', 'SharedFormSection']) app.component(name, pass)
  await renderToString(app)
  return found[0] ?? ''
}

function expectRealTab(link: string) {
  const url = new URL(link, 'https://liwan.test')
  const groups = manifest.settings!.groups!
  const tab = url.searchParams.get('tab')!
  expect(url.pathname, link).toBe('/settings/apps/finance')
  expect(groups.map(group => group.id), link).toContain(tab)
  expect(settingsActiveGroup(groups, url.hash, tab), link).toBe(tab)
}

describe('links to finance settings cards', () => {
  it('name the tab of the card from the bell, the setup checklist, the refusals and the currency card', () => {
    const tabbed = [
      ZATCA_SETTINGS_HREF, FISCAL_SETUP_TO, FINANCE_SETUP_TARGETS.zatca_not_onboarded, FINANCE_SETUP_TARGETS.zatca_test_environment,
      modeErrorLink(new ApiError(422, 'zatca_backlog_pending', 'x'))!.to,
    ]
    tabbed.forEach(expectRealTab)
  })

  it('name the tab of the card in every story', () => {
    const stories = resolve(import.meta.dirname, '../../../../../../stories')
    const links = readdirSync(stories, { recursive: true, encoding: 'utf8' })
      .filter(file => file.endsWith('.ts'))
      .flatMap(file => readFileSync(resolve(stories, file), 'utf8').match(/\/settings\/apps\/finance\?tab=[^'"`\s]+/g) ?? [])
    expect(links.length).toBeGreaterThan(0)
    links.forEach(expectRealTab)
  })

  it.each([
    ['approval process', ApprovalEdit], ['new analytic account', AccountNew], ['edit analytic account', AccountEdit],
    ['new analytic plan', PlanNew], ['edit analytic plan', PlanEdit],
  ])('name the tab of the card when the %s page goes back', async (_, page) => {
    expectRealTab(await backTo(page as Component))
  })
})

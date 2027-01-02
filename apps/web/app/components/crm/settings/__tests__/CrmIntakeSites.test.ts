import { afterEach, describe, expect, it, vi } from 'vitest'
import { ref } from 'vue'
import { renderGated, type GatedCase } from '../../../../utils/__tests__/renderGated'
import { intakeSites, pausedIntakeSites, serverIntake, webFormIntake } from '../../../../../stories/crm/settings/crmIntakeFixtures'

// The websites of an intake as its page draws them, for the identities and site states that decide what is offered.
const CAPABILITIES = ['crm.settings.read', 'integrations.read', 'integrations.manage']
const draw = (card: 'CrmIntakeSitesCard' | 'CrmIntakeSnippetCard', sites: typeof intakeSites, over: Partial<GatedCase> = {}) =>
  renderGated({ file: `components/crm/settings/${card}.vue`, props: { intake: webFormIntake }, data: { useIntegrationSites: sites }, capabilities: CAPABILITIES, ...over }, true)

afterEach(() => vi.unstubAllGlobals())

describe('the websites card of an intake', () => {
  it('lists a paused website and a switched-off lead form with the reason, instead of an empty card', async () => {
    const card = await draw('CrmIntakeSitesCard', pausedIntakeSites)
    expect(card.child('SharedPageState')[0]!.attrs.empty).toBe(false)
    expect(card.child('SharedStatusBadge').map(badge => badge.attrs.label)).toEqual(['crm.settings.intakes.sites.stopped.site', 'crm.settings.intakes.sites.stopped.leadForm'])
    expect(card.child('UButton').map(button => button.attrs.to)).toEqual(expect.arrayContaining(['/settings/integrations/sites/7', '/settings/integrations/sites/8']))
  })

  it('puts no badge on a form that sends', async () => {
    expect((await draw('CrmIntakeSitesCard', intakeSites)).child('SharedStatusBadge')).toEqual([])
  })

  it('is hidden while websites are outside the plan, and asks for the capability otherwise', async () => {
    expect((await draw('CrmIntakeSitesCard', intakeSites, { featuresOff: ['integrations.sites'] })).child('SharedRecordSection')).toEqual([])
    const unread = await draw('CrmIntakeSitesCard', intakeSites, { capabilities: ['crm.settings.read'] })
    expect(unread.child('SharedForbiddenState')).toHaveLength(1)
    expect(unread.child('SharedPageState')).toEqual([])
  })

  it('offers adding a website only where one can be added', async () => {
    const none = { items: [], total: 0 }
    expect((await draw('CrmIntakeSitesCard', none)).control('crm-intake-site-new')).toHaveLength(1)
    expect((await draw('CrmIntakeSitesCard', none, { retained: ['integrations.sites'] })).control('crm-intake-site-new')).toEqual([])
  })
})

describe('the snippet card of an intake', () => {
  it('enables the website form selector only after hydration', async () => {
    const drawHydrated = (hydrated: boolean) => draw('CrmIntakeSnippetCard', intakeSites, { hooks: { useHydrated: () => ref(hydrated) } })
    expect((await drawHydrated(false)).control('crm-intake-snippet-form')[0]?.attrs.disabled).toBe(true)
    expect((await drawHydrated(true)).control('crm-intake-snippet-form')[0]?.attrs.disabled).toBe(false)
  })

  it('leaves out the forms that send nothing', async () => {
    expect((await draw('CrmIntakeSnippetCard', pausedIntakeSites)).child('SharedRecordSection')).toEqual([])
    expect((await draw('CrmIntakeSnippetCard', intakeSites)).control('crm-intake-snippet')).toHaveLength(1)
  })
})


describe('the intake edit page', () => {
  const page = (record: typeof webFormIntake) => renderGated({
    file: 'pages/settings/apps/crm/intakes/[id]/edit.vue', params: { id: String(record.id) },
    data: { useCrmIntake: record }, capabilities: ['crm.settings.read'],
  }, true)

  it('keeps website forms and snippets together without offering intake-bound keys', async () => {
    const view = await page(webFormIntake)
    expect(view.child('CrmIntakeSitesCard')).toHaveLength(1)
    expect(view.child('CrmIntakeSnippetCard')).toHaveLength(1)
    expect(view.child('CrmIntakeKeysCard')).toEqual([])
    expect(view.child('CrmIntakeForm')).toEqual([])
    expect(view.child('UAlert')[0]?.attrs.description).toBe('crm.settings.intakes.form.purposeSummary')
  })

  it('keeps restricted server purposes visible with the server keys', async () => {
    const view = await page({ ...serverIntake, allow_sales_requests: true, submission_purpose: 'registration' })
    expect(view.child('CrmIntakeKeysCard')).toHaveLength(1)
    expect(view.child('CrmIntakeSitesCard')).toEqual([])
    expect(view.child('CrmIntakeSnippetCard')).toEqual([])
    expect(view.child('UAlert')[0]?.attrs.description).toBe('crm.settings.intakes.form.purposeSummary')
  })
})

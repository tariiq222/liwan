import { describe, expect, it } from 'vitest'
import { appRootFallback, canReach, canReachPath, firstAllowedPath, planDenialCode } from '../../../utils/accessPolicy'
import manifest from '../manifest'
import { setupTargetAccess } from '../../../composables/setup/setupSteps'
import ar from '../../../../i18n/locales/ar/inbox.json'
import en from '../../../../i18n/locales/en/inbox.json'

it('presents customer messages consistently without changing inbox routes', () => {
  expect(ar.inbox.title).toBe('رسائل العملاء')
  expect(ar.inbox.railLabel).toBe('الرسائل')
  expect(en.inbox.title).toBe('Customer Messages')
  expect(en.inbox.railLabel).toBe('Messages')
  expect(manifest.rail[0]).toMatchObject({ icon: 'i-lucide-messages-square', to: '/inbox' })
  expect(manifest.nav.find(item => item.to === '/inbox')?.icon).toBe('i-lucide-messages-square')
  expect(manifest.settings).toMatchObject({ icon: 'i-lucide-messages-square', to: '/settings/apps/inbox' })
})

const CHANNEL = '/settings/apps/inbox/channels/4'
const TEMPLATES = '/inbox/templates/channels/4'
const reach = (path: string, ...capabilities: string[]) => canReachPath({ capabilities }, path)

describe('inbox template pages', () => {
  it.each([TEMPLATES, `${TEMPLATES}/9`])('%s opens for a templates manager without channel administration, and for a channels manager', (path) => {
    expect(reach(path, 'inbox.templates.manage')).toBe(true)
    expect(reach(path, 'inbox.channels.manage')).toBe(true)
    expect(reach(path, 'inbox.conversations.read')).toBe(false)
    expect(reach(path)).toBe(false)
  })

  it('creating a template needs the templates capability, not channel administration', () => {
    expect(reach(`${TEMPLATES}/new`, 'inbox.templates.manage')).toBe(true)
    expect(reach(`${TEMPLATES}/new`, 'inbox.channels.manage')).toBe(false)
  })

  it('the channel pages stay behind channel administration', () => {
    expect(reach(CHANNEL, 'inbox.channels.manage')).toBe(true)
    expect(reach(CHANNEL, 'inbox.templates.manage')).toBe(false)
    expect(reach(CHANNEL, 'inbox.automation.manage')).toBe(false)
    expect(reach(CHANNEL, 'inbox.flows.manage')).toBe(false)
    expect(reach('/settings/apps/inbox/channels/new', 'inbox.templates.manage')).toBe(false)
  })
})

const FLOWS = '/inbox/flows/channels/4'
describe('inbox form pages', () => {
  it.each([FLOWS, `${FLOWS}/9`])('%s opens for a forms manager without channel administration, and for a channels manager', (path) => {
    expect(reach(path, 'inbox.flows.manage')).toBe(true)
    expect(reach(path, 'inbox.channels.manage')).toBe(true)
    expect(reach(path, 'inbox.conversations.read')).toBe(false)
    expect(reach(path)).toBe(false)
  })

  it('creating a form needs the forms capability, not channel administration', () => {
    expect(reach(`${FLOWS}/new`, 'inbox.flows.manage')).toBe(true)
    expect(reach(`${FLOWS}/new`, 'inbox.channels.manage')).toBe(false)
  })

  it('the responses page is part of the inbox: reading conversations opens it', () => {
    expect(reach('/inbox/flows/9', 'inbox.conversations.read')).toBe(true)
    expect(reach('/inbox/flows/9')).toBe(false)
  })
})

describe('inbox reports', () => {
  const REPORTS = '/inbox/reports'

  it('a reports-only role reaches the reports pages but not the conversations', () => {
    for (const path of [REPORTS, `${REPORTS}/costs`, `${REPORTS}/templates`, `${REPORTS}/templates/7`]) {
      expect(reach(path, 'inbox.reports.read')).toBe(true)
      expect(reach(path, 'inbox.conversations.read')).toBe(false)
    }
    expect(reach('/inbox', 'inbox.reports.read')).toBe(false)
    expect(reach('/inbox/12', 'inbox.reports.read')).toBe(false)
  })

  it('an agent without the reports capability keeps the conversations and never sees the reports', () => {
    expect(reach('/inbox', 'inbox.conversations.read')).toBe(true)
    expect(reach(REPORTS)).toBe(false)
  })

  it('opens the reports landing for a reports-only role when the inbox root is closed to it', () => {
    expect(appRootFallback({ capabilities: ['inbox.reports.read'] }, '/inbox')).toBe(REPORTS)
    expect(appRootFallback({ capabilities: ['inbox.conversations.read'] }, '/inbox')).toBeNull()
  })

  it('does not light the conversations item on a report page', () => {
    expect(manifest.isNavActive?.(`${REPORTS}/costs`, '/inbox')).toBe(false)
    expect(manifest.isNavActive?.('/inbox/12', '/inbox')).toBeUndefined()
    expect(manifest.isNavActive?.(`${REPORTS}/costs`, REPORTS)).toBeUndefined()
  })

  it('the number health pages stay behind channel administration, and its alerts reach the managers\' bell', () => {
    for (const page of ['health', 'profile']) {
      expect(reach(`${CHANNEL}/${page}`, 'inbox.channels.manage')).toBe(true)
      expect(reach(`${CHANNEL}/${page}`, 'inbox.templates.manage')).toBe(false)
      expect(reach(`${CHANNEL}/${page}`, 'inbox.reports.read')).toBe(false)
    }
    expect(manifest.bell?.capabilities).toContain('inbox.channels.manage')
    const kind = manifest.bell?.kinds?.find(item => item.kind === 'inbox.channel_health')
    expect(kind?.href({ channel_id: 4 })).toBe(`${CHANNEL}/health`)
    expect(kind?.title?.({ title: 'واتساب' }, (key: string) => key)).toBe('واتساب')
  })
})

describe('inbox catalog pages', () => {
  const CATALOG = '/inbox/catalog'
  const withFeatures = (capabilities: string[], features: string[]) => ({ capabilities, platform: { readable_features: features, writable_features: features } })
  const on = ['inbox.enabled', 'inbox.catalog']

  it('every catalog page needs the catalog capability, not channel or settings administration', () => {
    for (const path of [CATALOG, `${CATALOG}/new`, `${CATALOG}/3`, `${CATALOG}/3/items/new`, `${CATALOG}/3/items/9`]) {
      expect(canReachPath(withFeatures(['inbox.catalog.manage'], on), path)).toBe(true)
      expect(canReachPath(withFeatures(['inbox.channels.manage', 'inbox.settings.manage', 'inbox.conversations.read'], on), path)).toBe(false)
    }
  })

  it('the catalog pages and the orders page are closed when the tenant has no catalog feature', () => {
    expect(canReachPath(withFeatures(['inbox.catalog.manage'], ['inbox.enabled']), CATALOG)).toBe(false)
    expect(canReachPath(withFeatures(['inbox.conversations.read'], ['inbox.enabled']), '/inbox/orders')).toBe(false)
    expect(canReachPath(withFeatures(['inbox.conversations.read'], on), '/inbox/orders')).toBe(true)
  })

  it('a form answers page needs the forms feature besides reading conversations', () => {
    expect(canReachPath(withFeatures(['inbox.conversations.read'], ['inbox.enabled']), '/inbox/flows/4')).toBe(false)
    expect(canReachPath(withFeatures(['inbox.conversations.read'], ['inbox.enabled', 'inbox.flows']), '/inbox/flows/4')).toBe(true)
    expect(canReachPath(withFeatures(['inbox.flows.manage'], ['inbox.enabled', 'inbox.flows']), '/inbox/flows/4')).toBe(false)
  })
})

describe('inbox campaigns', () => {
  const CAMPAIGNS = '/inbox/campaigns'
  const PAGES = [CAMPAIGNS, `${CAMPAIGNS}/new`, `${CAMPAIGNS}/7`, `${CAMPAIGNS}/audiences`, `${CAMPAIGNS}/audiences/new`, `${CAMPAIGNS}/audiences/3`]

  it('a campaigns-only role reaches the campaign pages but not the conversations', () => {
    for (const path of PAGES) {
      expect(reach(path, 'inbox.campaigns.manage')).toBe(true)
      expect(reach(path, 'inbox.conversations.read')).toBe(false)
    }
    expect(reach('/inbox', 'inbox.campaigns.manage')).toBe(false)
    expect(reach('/inbox/12', 'inbox.campaigns.manage')).toBe(false)
  })

  it('an agent without the campaigns capability keeps the conversations and never sees the campaigns', () => {
    expect(reach('/inbox', 'inbox.conversations.read')).toBe(true)
    expect(reach(CAMPAIGNS, 'inbox.conversations.read', 'inbox.reports.read')).toBe(false)
  })

  it('matches the campaigns rule before the generic inbox rule', () => {
    const rules = manifest.routeCapabilities ?? []
    const campaigns = rules.findIndex(rule => rule.capability === 'inbox.campaigns.manage')
    const generic = rules.findIndex(rule => rule.capability === 'inbox.conversations.read')
    expect(campaigns).toBeGreaterThanOrEqual(0)
    expect(campaigns).toBeLessThan(generic)
    expect(rules[campaigns]?.feature).toBe('inbox.campaigns')
  })

  it('opens the campaigns landing for a campaigns-only role when the inbox root is closed to it', () => {
    expect(appRootFallback({ capabilities: ['inbox.campaigns.manage'] }, '/inbox')).toBe(CAMPAIGNS)
  })

  it('does not light the conversations item on a campaign page', () => {
    expect(manifest.isNavActive?.(`${CAMPAIGNS}/7`, '/inbox')).toBe(false)
    expect(manifest.isNavActive?.(`${CAMPAIGNS}/7`, CAMPAIGNS)).toBeUndefined()
  })

  it('offers the campaigns navigation entry and the settings part under the campaigns capability', () => {
    expect(manifest.nav.find(item => item.to === CAMPAIGNS)).toMatchObject({ capability: 'inbox.campaigns.manage', feature: 'inbox.campaigns' })
    expect(manifest.settings?.parts.find(part => part.id === 'campaigns')?.capability).toBe('inbox.campaigns.manage')
  })
})

describe('inbox templates, forms and automation rules routes', () => {
  const withFeatures = (capabilities: string[], features: string[]) => ({ capabilities, platform: { readable_features: features, writable_features: features } })
  const part = (id: string) => manifest.settings?.parts.find(item => item.id === id)
  const nav = (to: string) => manifest.nav.find(item => item.to === to)

  it('registers templates, forms, canned replies, catalog and rules in inbox nav instead of settings parts', () => {
    for (const id of ['templates', 'flows', 'canned-replies', 'catalog', 'rules']) {
      expect(part(id), id).toBeUndefined()
    }
    expect(nav('/inbox/templates')).toMatchObject({ capability: 'inbox.templates.manage', anyCapabilities: ['inbox.channels.manage'], feature: 'inbox.whatsapp' })
    expect(nav('/inbox/flows')).toMatchObject({ capability: 'inbox.flows.manage', anyCapabilities: ['inbox.channels.manage'], feature: 'inbox.flows' })
    expect(nav('/inbox/canned-replies')).toMatchObject({ capability: 'inbox.settings.manage' })
    expect(nav('/inbox/catalog')).toMatchObject({ capability: 'inbox.catalog.manage', feature: 'inbox.catalog' })
    expect(nav('/inbox/rules')).toMatchObject({ capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage', 'inbox.channels.manage'] })
    for (const path of ['/inbox/templates', '/inbox/flows', '/inbox/canned-replies', '/inbox/catalog', '/inbox/rules']) {
      expect(manifest.isNavActive?.(path, '/inbox'), path).toBe(false)
    }
  })

  it.each([
    ['templates', 'inbox.templates.manage', 'inbox.whatsapp'],
    ['flows', 'inbox.flows.manage', 'inbox.flows'],
  ])('the %s picker opens for its manager and for a channels manager only, and closes when its feature is off', (page, capability, feature) => {
    const path = `/inbox/${page}`
    expect(reach(path, capability)).toBe(true)
    expect(reach(path, 'inbox.channels.manage')).toBe(true)
    expect(reach(path, 'inbox.conversations.read')).toBe(false)
    expect(reach(path)).toBe(false)
    expect(canReachPath(withFeatures([capability], ['inbox.enabled']), path)).toBe(false)
    expect(canReachPath(withFeatures(['inbox.channels.manage'], ['inbox.enabled']), path)).toBe(false)
    expect(canReachPath(withFeatures([capability], ['inbox.enabled', feature]), path)).toBe(true)
    expect(canReachPath(withFeatures(['inbox.channels.manage'], ['inbox.enabled', feature]), path)).toBe(true)
  })

  it('the forms manager does not reach the templates picker, nor the reverse', () => {
    expect(reach('/inbox/templates', 'inbox.flows.manage')).toBe(false)
    expect(reach('/inbox/flows', 'inbox.templates.manage')).toBe(false)
  })

  it('the auto-reply board opens for a rule, settings or channel manager with automation on or off, and stays closed for an agent', () => {
    for (const features of [['inbox.enabled'], ['inbox.enabled', 'inbox.automation']]) {
      for (const capability of ['inbox.automation.manage', 'inbox.settings.manage', 'inbox.channels.manage']) {
        expect(canReachPath(withFeatures([capability], features), '/inbox/rules'), capability).toBe(true)
        expect(planDenialCode(withFeatures([capability], features), '/inbox/rules'), capability).toBeNull()
      }
      expect(canReachPath(withFeatures(['inbox.conversations.read', 'inbox.conversations.reply', 'inbox.campaigns.manage'], features), '/inbox/rules')).toBe(false)
    }
    expect(canReachPath(withFeatures(['inbox.automation.manage'], ['inbox.automation']), '/inbox/rules')).toBe(false)
  })

  it('a rule has no page of its own', () => {
    const pages = Object.keys(import.meta.glob('../../../pages/inbox/rules/**/*.vue'))
    expect(pages).toEqual(['../../../pages/inbox/rules/index.vue'])
    for (const path of ['/inbox/rules/new', '/inbox/rules/4']) {
      expect(canReachPath(withFeatures(['inbox.automation.manage', 'inbox.settings.manage'], ['inbox.enabled', 'inbox.automation']), path), path).toBe(false)
    }
  })
})

describe('inbox agents settings part', () => {
  it('opens for settings managers and for assign holders, who see no other part', () => {
    const part = manifest.settings?.parts.find(item => item.id === 'agents')
    expect(part).toMatchObject({ capability: 'inbox.settings.manage', anyCapabilities: ['inbox.conversations.assign'] })
    expect(manifest.settings?.groups?.find(group => group.id === 'basics')?.parts).toContain('agents')
    expect(canReachPath({ capabilities: ['inbox.conversations.assign'] }, '/settings/apps/inbox')).toBe(true)
    expect(canReachPath({ capabilities: ['inbox.settings.manage'] }, '/settings/apps/inbox')).toBe(true)
    expect(canReachPath({ capabilities: ['inbox.conversations.reply'] }, '/settings/apps/inbox')).toBe(false)
    const others = manifest.settings?.parts.filter(item => item.id !== 'agents') ?? []
    expect(others.some(item => [item.capability, ...(item.anyCapabilities ?? [])].includes('inbox.conversations.assign'))).toBe(false)
  })
})

describe('inbox departments and canned replies routes', () => {
  const ROUTES = [
    '/settings/apps/inbox/departments/new',
    '/settings/apps/inbox/departments/4/edit',
    '/inbox/canned-replies',
    '/inbox/canned-replies/new',
    '/inbox/canned-replies/9/edit',
  ]

  it.each(ROUTES)('%s requires inbox.settings.manage only', (path) => {
    expect(reach(path, 'inbox.settings.manage')).toBe(true)
    expect(reach(path, 'inbox.conversations.read')).toBe(false)
    expect(reach(path, 'inbox.channels.manage')).toBe(false)
    expect(reach(path, 'inbox.conversations.assign')).toBe(false)
    expect(reach(path)).toBe(false)
  })
})

describe('inbox landing and root fallback for single-capability roles', () => {
  const withFeatures = (capabilities: string[], features: string[]) => ({
    capabilities,
    platform: { readable_features: features, writable_features: features },
  })

  it.each([
    ['inbox.templates.manage', ['inbox.enabled', 'inbox.whatsapp'], '/inbox/templates'],
    ['inbox.flows.manage', ['inbox.enabled', 'inbox.flows'], '/inbox/flows'],
    ['inbox.catalog.manage', ['inbox.enabled', 'inbox.catalog'], '/inbox/catalog'],
    ['inbox.automation.manage', ['inbox.enabled', 'inbox.automation'], '/inbox/rules'],
    ['inbox.settings.manage', ['inbox.enabled'], '/inbox/canned-replies'],
    ['inbox.channels.manage', ['inbox.enabled', 'inbox.whatsapp'], '/inbox/templates'],
    ['inbox.channels.manage', ['inbox.enabled', 'inbox.flows'], '/inbox/flows'],
    // The auto-reply board needs no module of its own.
    ['inbox.automation.manage', ['inbox.enabled'], '/inbox/rules'],
    ['inbox.channels.manage', ['inbox.enabled'], '/inbox/rules'],
  ])('lands %s on %s when its features are open', (capability, features, expected) => {
    const identity = withFeatures([capability], features)
    expect(firstAllowedPath(identity)).toBe(expected)
    expect(appRootFallback(identity, '/inbox')).toBe(expected)
  })

  it.each([
    ['inbox.templates.manage', ['inbox.enabled'], '/account'],
    ['inbox.flows.manage', ['inbox.enabled'], '/account'],
    ['inbox.catalog.manage', ['inbox.enabled'], '/account'],
  ])('does not fall back into a feature-gated inbox page for %s when its sub-feature is off', (capability, features, expectedFirst) => {
    const identity = withFeatures([capability], features)
    expect(appRootFallback(identity, '/inbox')).toBeNull()
    expect(firstAllowedPath(identity)).toBe(expectedFirst)
  })
})

const CAPABILITIES = [
  'inbox.conversations.read', 'inbox.conversations.reply', 'inbox.settings.manage', 'inbox.channels.manage', 'inbox.campaigns.manage',
  'inbox.templates.manage', 'inbox.flows.manage', 'inbox.automation.manage', 'inbox.catalog.manage', 'inbox.reports.read',
]
const FEATURES = ['inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.campaigns', 'inbox.flows', 'inbox.automation', 'inbox.catalog', 'inbox.reports']
const READ_PAGES = [
  '/inbox', '/inbox/5', '/inbox/5/info', '/inbox/campaigns', '/inbox/campaigns/3', '/inbox/campaigns/audiences', '/inbox/campaigns/audiences/3',
    '/inbox/templates', TEMPLATES, `${TEMPLATES}/9`, '/inbox/flows', '/inbox/flows/channels/4', '/inbox/flows/channels/4/9', '/inbox/flows/9',
    '/inbox/canned-replies', '/inbox/catalog', '/inbox/catalog/2', '/inbox/catalog/2/items/7', '/inbox/rules', '/inbox/reports', '/inbox/orders',
]
const SETTINGS_PAGES = [
    '/settings/apps/inbox', '/settings/apps/inbox/working-hours', '/settings/apps/inbox/auto-messages/4', CHANNEL, `${CHANNEL}/health`,
    `${CHANNEL}/profile`, `${CHANNEL}/automation`, `${CHANNEL}/shortcuts`, `${CHANNEL}/import`,
]
const WRITE_PAGES = [
    '/inbox/campaigns/new', '/inbox/campaigns/audiences/new', `${TEMPLATES}/new`, '/inbox/flows/channels/4/new', '/inbox/canned-replies/new',
    '/inbox/canned-replies/3/edit', '/inbox/catalog/new', '/inbox/catalog/2/items/new',
    '/settings/apps/inbox/channels/new', '/settings/apps/inbox/departments/new', '/settings/apps/inbox/departments/3/edit',
]

describe.each([false, true])('a tenant that can only read the inbox (demo %s)', (is_demo) => {
  const reader = { capabilities: CAPABILITIES, platform: { readable_features: FEATURES, writable_features: [], is_demo } }

  it.each(READ_PAGES)('opens %s', (path) => {
    expect(canReachPath(reader, path)).toBe(true)
    expect(planDenialCode(reader, path)).toBeNull()
  })

  it.each(SETTINGS_PAGES)('keeps ordinary read-only settings and refuses demo settings at %s', path => {
    expect(canReachPath(reader, path)).toBe(!is_demo)
    expect(planDenialCode(reader, path)).toBeNull()
  })

  it.each(WRITE_PAGES)('closes %s', (path) => {
    expect(canReachPath(reader, path)).toBe(false)
    expect(planDenialCode(reader, path)).toBe('feature_not_included')
  })

  it('offers no change through any capability', () => {
    for (const capability of CAPABILITIES.filter(key => !key.endsWith('.read'))) expect(canReach(reader, capability), capability).toBe(false)
  })
})

describe('a tenant that can write the inbox', () => {
  const writer = { capabilities: CAPABILITIES, platform: { readable_features: FEATURES, writable_features: FEATURES } }

  it.each([...READ_PAGES, ...SETTINGS_PAGES, ...WRITE_PAGES])('opens %s', (path) => {
    expect(canReachPath(writer, path)).toBe(true)
    expect(planDenialCode(writer, path)).toBeNull()
  })

  it('offers every change through its capability, and the channel setup step', () => {
    for (const capability of CAPABILITIES) expect(canReach(writer, capability), capability).toBe(true)
    expect(setupTargetAccess(writer, 'channels').kind).toBe('open')
    // The channels tab opens for a reader too, but connecting one does not.
    expect(setupTargetAccess({ ...writer, platform: { readable_features: FEATURES, writable_features: [] } }, 'channels').kind).toBe('permission')
  })
})

describe('demo inbox hosting restrictions with stale management grants', () => {
  const demo = { capabilities: CAPABILITIES, platform: { readable_features: FEATURES, writable_features: FEATURES, is_demo: true } }
  it.each([...SETTINGS_PAGES, ...WRITE_PAGES.filter(path => path.startsWith('/settings/'))])('refuses sensitive settings %s', path => {
    expect(canReachPath(demo, path)).toBe(false)
  })
})

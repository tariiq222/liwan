import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { DEFAULT_STUBS, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { canUse, featureForCapability } from '../../modules/registry'
import * as inboxBoardLinks from '../../utils/inboxBoardLinks'
import { canReach, isCustomerCommercialEnabled, type AccessIdentity } from '../../utils/accessPolicy'
import { visibleSettingsPages } from '../../composables/nav/shellModules'

type MessagingIdentity = Exclude<AccessIdentity, null | undefined> & { commercial?: { mode: 'saas' | 'non_saas' } }

const file = resolve(import.meta.dirname, '../settings/messaging/index.vue')
const passthrough = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })

const SharedRouteTabs = Vue.defineComponent({
  inheritAttrs: false,
  props: ['items', 'ariaLabel'],
  setup: props => () => Vue.h(
    'nav',
    { 'data-testid': 'route-tabs', 'aria-label': props.ariaLabel },
    (props.items as Array<{ key: string; label: string; active: boolean }>).map(item =>
      Vue.h('a', { 'data-testid': item.key, 'data-active': String(item.active) }, item.label),
    ),
  ),
})
const SharedSettingsNavList = Vue.defineComponent({
  inheritAttrs: false,
  props: ['id', 'title', 'description', 'testId'],
  setup: (props, { slots }) => () => Vue.h('section', { id: props.id, 'data-testid': props.testId, 'data-title': props.title }, slots.default?.()),
})
const SharedSettingsNavRow = Vue.defineComponent({
  inheritAttrs: false,
  props: ['label', 'summary', 'icon', 'tint', 'to', 'testId'],
  setup: props => () => Vue.h('a', {
    'data-testid': props.testId,
    'data-to': typeof props.to === 'string' ? props.to : JSON.stringify(props.to),
    'data-icon': props.icon,
    'data-tint': props.tint,
  }, props.label),
})

function renderMessaging(options: {
  identity: MessagingIdentity
  saas?: boolean
  query?: Record<string, string>
  hash?: string
}) {
  const identity = options.identity ? { ...options.identity, customerCommercialEnabled: options.saas === true } : options.identity
  const visible = visibleSettingsPages(identity).find(({ page }) => page.id === 'messaging')
  const parts = visible?.parts ?? []
  const buildTabs = (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
    const shown = defs.filter(def => def.visible)
    if (shown.length < 2) return []
    return shown.map(def => ({ key: `settings-domain-tab-${def.id}`, label: def.labelKey, to: def.to, active: def.active }))
  }

  return renderShared(file, {}, {}, {
    stubs: {
      ...DEFAULT_STUBS,
      SharedSettingsPage: passthrough,
      SharedPageHeader: Vue.defineComponent({
        inheritAttrs: false,
        props: ['title', 'description', 'icon'],
        setup: props => () => Vue.h('header', {
          'data-testid': 'page-header',
          'data-title': props.title,
          'data-description': props.description,
          'data-icon': props.icon,
        }),
      }),
      SharedForbiddenState: Vue.defineComponent({ setup: () => () => Vue.h('div', { 'data-testid': 'forbidden' }) }),
      SharedRouteTabs,
      SharedSettingsNavList,
      SharedSettingsNavRow,
    },
    globals: {
      useRoute: () => ({ path: '/settings/messaging', query: options.query ?? {}, hash: options.hash ?? '' }),
      useHydrated: () => Vue.ref(true),
      useMe: () => ({ me: Vue.ref(identity) }),
      useAccess: () => ({ can: (cap: string) => canReach(identity, cap) }),
      useSettingsPage: () => ({
        parts: Vue.computed(() => parts),
        shows: (id: string) => parts.some(part => part.id === id),
      }),
      useSettingsDomain: () => ({
        title: Vue.computed(() => 'settings.domains.messaging.title'),
        description: Vue.computed(() => 'settings.domains.messaging.description'),
        icon: Vue.computed(() => 'i-lucide-mail'),
        buildTabs,
      }),
    },
    modules: {
      '@/utils/inboxBoardLinks': inboxBoardLinks,
      '@/components/settings/MailDomainCard.vue': {
        __esModule: true,
        default: Vue.defineComponent({ setup: () => () => Vue.h('section', { id: 'mail', 'data-testid': 'mail-domain-card' }) }),
      },
      '@/components/settings/MessageTemplatesListCard.vue': {
        __esModule: true,
        default: Vue.defineComponent({ setup: () => () => Vue.h('section', { id: 'templates', 'data-testid': 'message-templates-list-card' }) }),
      },
      '@/composables/nav/shellModules': { visibleSettingsPages },
      '@/utils/accessPolicy': { isCustomerCommercialEnabled },
    },
  })
}

const FULL_FEATURES = [
  'integrations.enabled',
  'finance.enabled', 'subscriptions.enabled', 'pmo.enabled', 'appointments.enabled',
  'inbox.enabled', 'inbox.automation', 'chat.enabled',
]
const FULL_SAAS_ADMIN: MessagingIdentity = {
  commercial: { mode: 'saas' },
  capabilities: [
    'settings.company.read',
    'mail.domain.manage',
    'mail.templates.manage',
    'integrations.read',
    'finance.setup.read',
    'subscriptions.settings.manage',
    'pmo.settings.manage',
    'appointments.bookings.manage',
    'inbox.automation.manage',
    'inbox.channels.manage',
    'chat.settings.manage',
  ],
  platform: {
    readable_features: FULL_FEATURES,
    writable_features: FULL_FEATURES,
  },
}

describe('settings/messaging page', () => {
  it('keeps a non-SaaS tenant mail domain hidden in a commercial-enabled deployment', async () => {
    const html = await renderMessaging({ identity: { ...FULL_SAAS_ADMIN, commercial: { mode: 'non_saas' } }, saas: true })
    expect(html).not.toContain('data-testid="mail-domain-card"')
  })
  it('treats mail.* as featureless in registry.ts so mail.domain.manage and mail.templates.manage work on real SaaS sessions with identity.platform', () => {
    expect(featureForCapability('mail.domain.manage')).toBeNull()
    expect(featureForCapability('mail.templates.manage')).toBeNull()
    const realSaasSession: AccessIdentity = {
      capabilities: ['mail.domain.manage', 'mail.templates.manage'],
      platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] },
    }
    expect(canUse(realSaasSession, 'mail.domain.manage')).toBe(true)
    expect(canReach(realSaasSession, 'mail.domain.manage')).toBe(true)
    expect(canUse(realSaasSession, 'mail.templates.manage')).toBe(true)
    expect(canReach(realSaasSession, 'mail.templates.manage')).toBe(true)
  })

  it('renders all 3 tabs, all reminder/channel/general rows, MessageTemplatesListCard, and MailDomainCard for a full SaaS admin', async () => {
    const html = await renderMessaging({ identity: FULL_SAAS_ADMIN, saas: true })
    expect(html).toContain('data-title="settings.domains.messaging.title"')
    expect(html).toContain('data-icon="i-lucide-mail"')
    const tabOrder = ['settings-domain-tab-reminders', 'settings-domain-tab-channels', 'settings-domain-tab-settings'].map(id => html.indexOf(id))
    expect(tabOrder.every(i => i >= 0)).toBe(true)
    expect(tabOrder).toEqual([...tabOrder].sort((a, b) => a - b))
    expect(html).toContain('data-testid="settings-domain-tab-reminders" data-active="true"')

    // Tab 1: reminders + MessageTemplatesListCard
    expect(html).toContain('data-testid="messaging-row-finance-reminders" data-to="/settings/apps/finance?tab=compliance#payment-reminders"')
    expect(html).toContain('data-testid="messaging-row-subscriptions-notices" data-to="/settings/apps/subscriptions#notices"')
    expect(html).toContain('data-testid="messaging-row-project-reminders" data-to="/settings/apps/projects?tab=reminders#project-reminders"')
    expect(html).toContain('data-testid="messaging-row-appointment-reminders" data-to="/settings/apps/appointments"')
    expect(html).toContain('data-testid="messaging-row-inbox-automation" data-to="/inbox/rules?node=away"')
    expect(html).toContain('data-testid="message-templates-list-card"')

    // Tab 2: channels (MailDomainCard + communications + WhatsApp/inbox channels)
    expect(html).toContain('data-testid="mail-domain-card"')
    expect(html).toContain('data-testid="messaging-row-communications" data-to="/settings/integrations/communications"')
    expect(html).toContain('data-testid="messaging-row-inbox-channels" data-to="/settings/apps/inbox?tab=channels"')
    expect(html).toContain('data-icon="i-liwan-whatsapp"')

    // Tab 3: settings (internal chat + working hours)
    expect(html).toContain('data-testid="messaging-row-chat" data-to="/settings/apps/chat"')
    expect(html).toContain('data-testid="messaging-row-working-hours" data-to="/inbox/rules?node=hours"')
  })

  it('enforces R8: hides MailDomainCard in non_saas even when mail.domain.manage is held, and shows forbidden for mail-only users', async () => {
    const nonSaasAdmin = await renderMessaging({ identity: { ...FULL_SAAS_ADMIN, commercial: { mode: 'non_saas' } }, saas: true })
    expect(nonSaasAdmin).not.toContain('data-testid="mail-domain-card"')
    expect(nonSaasAdmin).toContain('data-testid="messaging-row-communications"')
    expect(nonSaasAdmin).toContain('data-testid="message-templates-list-card"')

    const mailOnlyIdentity: MessagingIdentity = {
      commercial: { mode: 'non_saas' },
      capabilities: ['mail.domain.manage'],
      platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] },
    }
    const mailOnlyNonSaas = await renderMessaging({ identity: mailOnlyIdentity, saas: false })
    expect(mailOnlyNonSaas).toContain('data-testid="forbidden"')
    expect(mailOnlyNonSaas).not.toContain('data-testid="mail-domain-card"')

    const mailOnlySaas = await renderMessaging({ identity: { ...mailOnlyIdentity, commercial: { mode: 'saas' } }, saas: true })
    expect(mailOnlySaas).not.toContain('data-testid="forbidden"')
    expect(mailOnlySaas).not.toContain('data-testid="route-tabs"')
    expect(mailOnlySaas).toContain('data-testid="mail-domain-card"')
  })

  it('lands a mail.templates.manage-only user cleanly on /settings/messaging showing MessageTemplatesListCard in both non_saas and saas', async () => {
    const templatesOnly: AccessIdentity = {
      capabilities: ['mail.templates.manage'],
      platform: { readable_features: ['pmo.enabled'], writable_features: ['pmo.enabled'] },
    }

    for (const saas of [false, true]) {
      const html = await renderMessaging({ identity: templatesOnly, saas })
      expect(html).not.toContain('data-testid="forbidden"')
      expect(html).not.toContain('data-testid="route-tabs"')
      expect(html).toContain('data-testid="messaging-tab-reminders"')
      expect(html).toContain('data-testid="message-templates-list-card"')
      expect(html).not.toContain('data-testid="mail-domain-card"')
      expect(html).not.toContain('data-testid="messaging-tab-channels"')
      expect(html).not.toContain('data-testid="messaging-tab-settings"')
    }
  })

  it('shows reminder rows without MessageTemplatesListCard for a finance.setup.read user who lacks mail.templates.manage', async () => {
    const financeOnly: AccessIdentity = {
      capabilities: ['finance.setup.read'],
      platform: { readable_features: ['finance.enabled'], writable_features: ['finance.enabled'] },
    }
    const html = await renderMessaging({ identity: financeOnly, saas: true })
    expect(html).not.toContain('data-testid="forbidden"')
    expect(html).toContain('data-testid="messaging-tab-reminders"')
    expect(html).toContain('data-testid="messaging-row-finance-reminders"')
    expect(html).not.toContain('data-testid="message-templates-list-card"')
  })

  it('activates channels tab on #mail, reminders tab on #templates, and settings tab on ?tab=settings, and hides rows whose app/sub-feature is unavailable', async () => {
    const mailHashHtml = await renderMessaging({ identity: FULL_SAAS_ADMIN, saas: true, hash: '#mail' })
    expect(mailHashHtml).toContain('data-testid="settings-domain-tab-channels" data-active="true"')

    const templatesHashHtml = await renderMessaging({ identity: FULL_SAAS_ADMIN, saas: true, query: { tab: 'settings' }, hash: '#templates' })
    expect(templatesHashHtml).toContain('data-testid="settings-domain-tab-reminders" data-active="true"')

    const settingsTabHtml = await renderMessaging({ identity: FULL_SAAS_ADMIN, saas: true, query: { tab: 'settings' } })
    expect(settingsTabHtml).toContain('data-testid="settings-domain-tab-settings" data-active="true"')

    // Inbox settings manager without automation/channels cannot reach auto-messages, channels, or working hours.
    const limitedInbox = await renderMessaging({
      identity: {
        capabilities: ['inbox.settings.manage', 'pmo.settings.manage'],
        platform: { readable_features: ['inbox.enabled', 'pmo.enabled'], writable_features: ['inbox.enabled', 'pmo.enabled'] },
      },
      saas: true,
    })
    expect(limitedInbox).toContain('data-testid="messaging-row-project-reminders"')
    expect(limitedInbox).not.toContain('data-testid="messaging-row-inbox-automation"')
    expect(limitedInbox).not.toContain('data-testid="messaging-row-inbox-channels"')
    expect(limitedInbox).not.toContain('data-testid="messaging-row-working-hours"')
    expect(limitedInbox).not.toContain('data-testid="messaging-row-finance-reminders"')
    expect(limitedInbox).not.toContain('data-testid="message-templates-list-card"')
  })

  it('denies settings.company.read-only and lands integrations.read-only on channels and chat.settings.manage-only on settings without an empty reminders tab', async () => {
    const companyOnlyHtml = await renderMessaging({
      identity: { capabilities: ['settings.company.read'] },
      saas: true,
    })
    expect(companyOnlyHtml).toContain('data-testid="forbidden"')
    expect(companyOnlyHtml).not.toContain('data-testid="messaging-tab-reminders"')
    expect(companyOnlyHtml).not.toContain('data-testid="messaging-tab-channels"')
    expect(companyOnlyHtml).not.toContain('data-testid="messaging-tab-settings"')

    const integrationsOnlyHtml = await renderMessaging({
      identity: {
        capabilities: ['integrations.read'],
        platform: { readable_features: ['integrations.enabled'], writable_features: ['integrations.enabled'] },
      },
      saas: false,
    })
    expect(integrationsOnlyHtml).not.toContain('data-testid="forbidden"')
    expect(integrationsOnlyHtml).not.toContain('data-testid="route-tabs"')
    expect(integrationsOnlyHtml).not.toContain('data-testid="messaging-tab-reminders"')
    expect(integrationsOnlyHtml).not.toContain('data-testid="messaging-tab-settings"')
    expect(integrationsOnlyHtml).toContain('data-testid="messaging-tab-channels"')
    expect(integrationsOnlyHtml).toContain('data-testid="messaging-row-communications"')

    const chatOnlyHtml = await renderMessaging({
      identity: {
        capabilities: ['chat.settings.manage'],
        platform: { readable_features: ['chat.enabled'], writable_features: ['chat.enabled'] },
      },
      saas: false,
    })
    expect(chatOnlyHtml).not.toContain('data-testid="forbidden"')
    expect(chatOnlyHtml).not.toContain('data-testid="route-tabs"')
    expect(chatOnlyHtml).not.toContain('data-testid="messaging-tab-reminders"')
    expect(chatOnlyHtml).not.toContain('data-testid="messaging-tab-channels"')
    expect(chatOnlyHtml).toContain('data-testid="messaging-tab-settings"')
    expect(chatOnlyHtml).toContain('data-testid="messaging-row-chat"')
  })

  it('shows forbidden state when the user has no messaging capabilities', async () => {
    const html = await renderMessaging({ identity: { capabilities: [] }, saas: true })
    expect(html).toContain('data-testid="forbidden"')
  })
})

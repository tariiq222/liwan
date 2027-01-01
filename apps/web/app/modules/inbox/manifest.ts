import { CHANNEL_KIND_FEATURE } from '../../composables/inbox/inboxChannelKind'
import type { AppManifest } from '../types'
import { inboxAppCard } from './appCard'
import { inboxShiftBellHref, inboxShiftBellTitleInApp } from './bell'
import { INBOX_AWAY_STEP, INBOX_HOURS_STEP, INBOX_TEAMS_STEP } from '../../utils/inboxBoardLinks'
import { INBOX_COMPANY_HOURS_FEATURES } from './companyHours'
import { inboxSidebar } from './sidebar'

const manifest: AppManifest = {
  id: 'inbox',
  feature: 'inbox.enabled',
  opensReadOnly: true,
  routePrefixes: ['/inbox'],
  rail: [{ id: 'inbox', labelKey: 'inbox.title', shortLabelKey: 'inbox.railLabel', icon: 'i-lucide-messages-square', to: '/inbox', order: 90 }],
  nav: [
    { to: '/inbox', labelKey: 'inbox.nav.conversations', icon: 'i-lucide-messages-square', shortcut: 't', capability: 'inbox.conversations.read' },
    { to: '/inbox/campaigns', labelKey: 'inbox.nav.campaigns', icon: 'i-lucide-megaphone', shortcut: '', capability: 'inbox.campaigns.manage', feature: 'inbox.campaigns' },
    { to: '/inbox/templates', labelKey: 'inbox.templates.title', icon: 'i-lucide-file-text', shortcut: '', capability: 'inbox.templates.manage', anyCapabilities: ['inbox.channels.manage'], feature: 'inbox.whatsapp' },
    { to: '/inbox/flows', labelKey: 'inbox.flows.title', icon: 'i-lucide-clipboard-list', shortcut: '', capability: 'inbox.flows.manage', anyCapabilities: ['inbox.channels.manage'], feature: 'inbox.flows' },
    { to: '/inbox/canned-replies', labelKey: 'inbox.settings.canned.title', icon: 'i-lucide-message-square-quote', shortcut: '', capability: 'inbox.settings.manage' },
    { to: '/inbox/catalog', labelKey: 'inbox.catalog.title', icon: 'i-lucide-store', shortcut: '', capability: 'inbox.catalog.manage', feature: 'inbox.catalog' },
    { to: '/inbox/rules', labelKey: 'inbox.automation.rules.title', icon: 'i-lucide-list-checks', shortcut: '', capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage', 'inbox.channels.manage'] },
    { to: '/inbox/reports', labelKey: 'inbox.nav.reports', icon: 'i-lucide-chart-column', shortcut: '', capability: 'inbox.reports.read', feature: 'inbox.reports' },
    { to: '/inbox/orders', labelKey: 'inbox.nav.orders', icon: 'i-lucide-shopping-cart', shortcut: '', capability: 'inbox.conversations.read', feature: 'inbox.catalog' },
  ],
  // Every area capability also needs its own sub-feature beside `inbox.enabled`, exactly as the server gates it:
  // a tenant that switched WhatsApp, forms, automation, reports or campaigns off gets no entry or route for them.
  subFeatures: {
    'inbox.catalog.': 'inbox.catalog', 'inbox.orders.': 'inbox.catalog',
    'inbox.templates.': 'inbox.whatsapp', 'inbox.flows.': 'inbox.flows',
    'inbox.automation.': 'inbox.automation', 'inbox.reports.': 'inbox.reports',
    'inbox.campaigns.': 'inbox.campaigns',
  },
  connectFeatures: Object.values(CHANNEL_KIND_FEATURE),
  settings: {
    id: 'inbox', labelKey: 'inbox.title', icon: 'i-lucide-messages-square', to: '/settings/apps/inbox',
    domain: 'customer-support', tint: 'teal',
    parts: [
      { id: 'policy', labelKey: 'inbox.settings.policy.title', icon: 'i-lucide-shield-check', capability: 'inbox.settings.manage' },
      { id: 'presets', labelKey: 'inbox.settings.presets.title', icon: 'i-lucide-wand-sparkles', capability: 'inbox.settings.manage' },
      { id: 'teams', labelKey: 'inbox.settings.teams.title', icon: 'i-lucide-network', capability: 'inbox.settings.manage', to: INBOX_TEAMS_STEP },
      { id: 'agents', labelKey: 'inbox.settings.agents.title', icon: 'i-lucide-user-round-check', capability: 'inbox.settings.manage', anyCapabilities: ['inbox.conversations.assign'], feature: 'inbox.team' },
      { id: 'tags', labelKey: 'inbox.settings.tags.title', icon: 'i-lucide-tags', capability: 'inbox.settings.manage' },
      // Both are steps of the auto-reply board. Company hours open while any module that reads them is on (the route rule of
      // the hours step); the messages belong to automation, which the board's own page does not ask for.
      { id: 'working-hours', labelKey: 'inbox.automation.hours.title', icon: 'i-lucide-clock', capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage'], to: INBOX_HOURS_STEP },
      { id: 'auto-messages', labelKey: 'inbox.automation.messages.title', icon: 'i-lucide-bot-message-square', capability: 'inbox.automation.manage', feature: 'inbox.automation', to: INBOX_AWAY_STEP },
      { id: 'campaigns', labelKey: 'inbox.campaigns.settings.title', icon: 'i-lucide-megaphone', capability: 'inbox.campaigns.manage' },
      // Channel administration, or the read-only reference list of the channels a templates, forms or automation
      // manager may work on; those roles never receive channel administration.
      { id: 'channels', labelKey: 'inbox.settings.channels.title', icon: 'i-lucide-plug-zap', capability: 'inbox.channels.manage', anyCapabilities: ['inbox.templates.manage', 'inbox.flows.manage', 'inbox.automation.manage'], within: '/settings/apps/inbox/channels', navTo: '/settings/apps/inbox?tab=channels#channels' },
    ],
    // The page's tabs; the presets sit above them. The teams and the automatic replies link out to the board.
    groups: [
      { id: 'basics', labelKey: 'inbox.settings.groups.basics', parts: ['policy', 'teams', 'agents', 'tags'] },
      { id: 'replies', labelKey: 'inbox.settings.groups.replies', parts: ['working-hours', 'auto-messages', 'campaigns'] },
      { id: 'channels', labelKey: 'inbox.settings.groups.channels', parts: ['channels'] },
    ],
  },
  sidebar: inboxSidebar,
  appCard: inboxAppCard,
  contextLinks: () => [
    { id: 'inbox-new-campaign', labelKey: 'inbox.campaigns.new', icon: 'i-lucide-plus', to: '/inbox/campaigns/new', capability: 'inbox.campaigns.manage', feature: 'inbox.campaigns', pinned: true },
    { id: 'inbox-conversations', labelKey: 'inbox.nav.conversations', icon: 'i-lucide-messages-square', to: '/inbox', capability: 'inbox.conversations.read' },
    { id: 'inbox-campaigns', labelKey: 'inbox.nav.campaigns', icon: 'i-lucide-megaphone', to: '/inbox/campaigns', capability: 'inbox.campaigns.manage', feature: 'inbox.campaigns' },
    { id: 'inbox-templates', labelKey: 'inbox.templates.title', icon: 'i-lucide-file-text', to: '/inbox/templates', capability: 'inbox.templates.manage', anyCapabilities: ['inbox.channels.manage'], feature: 'inbox.whatsapp' },
    { id: 'inbox-flows', labelKey: 'inbox.flows.title', icon: 'i-lucide-clipboard-list', to: '/inbox/flows', capability: 'inbox.flows.manage', anyCapabilities: ['inbox.channels.manage'], feature: 'inbox.flows' },
    { id: 'inbox-canned-replies', labelKey: 'inbox.settings.canned.title', icon: 'i-lucide-message-square-quote', to: '/inbox/canned-replies', capability: 'inbox.settings.manage' },
    { id: 'inbox-catalog', labelKey: 'inbox.catalog.title', icon: 'i-lucide-store', to: '/inbox/catalog', capability: 'inbox.catalog.manage', feature: 'inbox.catalog' },
    { id: 'inbox-rules', labelKey: 'inbox.automation.rules.title', icon: 'i-lucide-list-checks', to: '/inbox/rules', capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage', 'inbox.channels.manage'] },
    { id: 'inbox-reports', labelKey: 'inbox.nav.reports', icon: 'i-lucide-chart-column', to: '/inbox/reports', capability: 'inbox.reports.read', feature: 'inbox.reports' },
    { id: 'inbox-orders', labelKey: 'inbox.nav.orders', icon: 'i-lucide-shopping-cart', to: '/inbox/orders', capability: 'inbox.conversations.read', feature: 'inbox.catalog' },
  ],
  landing: [
    { path: '/inbox', capability: 'inbox.conversations.read' },
    { path: '/inbox/campaigns', capability: 'inbox.campaigns.manage' },
    { path: '/inbox/reports', capability: 'inbox.reports.read' },
    { path: '/inbox/templates', capability: 'inbox.templates.manage', anyCapabilities: ['inbox.channels.manage'] },
    { path: '/inbox/flows', capability: 'inbox.flows.manage', anyCapabilities: ['inbox.channels.manage'] },
    { path: '/inbox/catalog', capability: 'inbox.catalog.manage' },
    { path: '/inbox/canned-replies', capability: 'inbox.settings.manage' },
    { path: '/inbox/rules', capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage', 'inbox.channels.manage'] },
  ],
  // The conversations item is not lit on pages that have their own items in the Inbox sidebar.
  isNavActive: (path, target) => (target === '/inbox' && /^\/inbox\/(?:campaigns|reports|orders|templates|flows|canned-replies|catalog|rules)(?:\/|$)/.test(path) ? false : undefined),
  routeCapabilities: [
    // Campaigns have their own capability and sub-feature, matched before the generic inbox rule.
    { pattern: /^\/inbox\/campaigns(?:\/|$)/, capability: 'inbox.campaigns.manage', feature: 'inbox.campaigns' },
    // Reports are agent-performance data: their own capability and sub-feature, matched before the generic inbox rule.
    { pattern: /^\/inbox\/reports(?:\/|$)/, capability: 'inbox.reports.read', feature: 'inbox.reports' },
    // First match wins: the orders page needs the catalog feature besides reading conversations.
    { pattern: /^\/inbox\/orders(?:\/|$)/, capability: 'inbox.conversations.read', feature: 'inbox.catalog' },
    // Templates: creating needs templates.manage; browsing/editing opens for templates.manage or channels.manage.
    { pattern: /^\/inbox\/templates\/channels\/[^/]+\/new$/, capability: 'inbox.templates.manage', feature: 'inbox.whatsapp' },
    { pattern: /^\/inbox\/templates(?:\/|$)/, capability: 'inbox.templates.manage', anyCapabilities: ['inbox.channels.manage'], match: 'any', feature: 'inbox.whatsapp' },
    // Forms (WhatsApp Flows): creating needs flows.manage; channel lists/builders open for flows.manage or channels.manage;
    // a form's responses page (/inbox/flows/:flowId) stays open for conversation readers.
    { pattern: /^\/inbox\/flows\/channels\/[^/]+\/new$/, capability: 'inbox.flows.manage', feature: 'inbox.flows' },
    { pattern: /^\/inbox\/flows\/channels(?:\/|$)/, capability: 'inbox.flows.manage', anyCapabilities: ['inbox.channels.manage'], match: 'any', feature: 'inbox.flows' },
    { pattern: /^\/inbox\/flows$/, capability: 'inbox.flows.manage', anyCapabilities: ['inbox.channels.manage'], match: 'any', feature: 'inbox.flows' },
    { pattern: /^\/inbox\/flows\/[^/]+$/, capability: 'inbox.conversations.read', feature: 'inbox.flows' },
    { pattern: /^\/inbox\/canned-replies(?:\/|$)/, capability: 'inbox.settings.manage' },
    { pattern: /^\/inbox\/catalog(?:\/|$)/, capability: 'inbox.catalog.manage', feature: 'inbox.catalog' },
    // A link to the company hours step. It gates the entries that lead there, not the page: the route guard asks about the
    // path alone, which the rule below answers.
    {
      pattern: /^\/inbox\/rules$/, link: INBOX_HOURS_STEP, capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage'], match: 'any',
      capabilityFeature: 'inbox.enabled', anyFeatures: INBOX_COMPANY_HOURS_FEATURES,
    },
    // A link to the teams, which the board draws while their module is on.
    { pattern: /^\/inbox\/rules$/, link: INBOX_TEAMS_STEP, capability: 'inbox.settings.manage', capabilityFeature: 'inbox.enabled', openModule: 'inbox.team' },
    // The auto-reply board holds steps of several modules, so the page needs none: each step follows its own.
    { pattern: /^\/inbox\/rules$/, capability: 'inbox.automation.manage', anyCapabilities: ['inbox.settings.manage', 'inbox.channels.manage'], match: 'any', capabilityFeature: 'inbox.enabled' },
    { pattern: /^\/inbox(?:\/|$)/, capability: 'inbox.conversations.read' },
    // The pages of one channel kind follow its module: the TikTok ones, then the WhatsApp ones.
    { pattern: /^\/settings\/apps\/inbox\/channels\/[^/]+\/import$/, capability: 'inbox.channels.manage', feature: 'inbox.tiktok' },
    { pattern: /^\/settings\/apps\/inbox\/channels\/[^/]+\/(?:health|profile)$/, capability: 'inbox.channels.manage', feature: 'inbox.whatsapp' },
    // A channel of either kind is created here: the page offers the kinds whose module is on and refuses when none is,
    // and the server checks the chosen kind's feature, so the route itself needs the capability only.
    { pattern: /^\/settings\/apps\/inbox\/channels\/new$/, capability: 'inbox.channels.manage' },
  ],
  bell: {
    // Each of these implies no other, so each one that rings a row is listed.
    capabilities: ['inbox.conversations.read', 'inbox.channels.manage', 'inbox.settings.manage'],
    kinds: [
      { kind: 'inbox.assigned', href: row => `/inbox/${row.conversation_id}` },
      { kind: 'inbox.first_response', href: row => `/inbox/${row.conversation_id}` },
      // Number health rings only for warnings and dangers, and only for the channel managers.
      { kind: 'inbox.channel_health', href: row => `/settings/apps/inbox/channels/${row.channel_id}/health`, title: row => String(row.title) },
      // The outcome of a shift request asked of HR, for a settings manager without HR rights.
      { kind: 'inbox.shift_request_decided', href: inboxShiftBellHref, title: inboxShiftBellTitleInApp },
    ],
  },
}
export default manifest

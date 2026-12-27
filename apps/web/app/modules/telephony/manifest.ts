import type { AppManifest } from '../types'

/**
 * The telephony application's web surface. Everything here is data: the shell discovers this file, so no navigation
 * or `nuxt.config.ts` change is needed (web-rules). `telephony.use` gates the call log; every part of the settings page
 * needs `telephony.manage`, and the queue parts and pages also need the `telephony.queues` feature. The agents page is
 * the supervisor's: `telephony.supervise` and the queues feature. A tenant that may only read telephony opens the pages
 * and changes nothing (`opensReadOnly`); the call chip needs the feature writable.
 */
const QUEUES_FEATURE = 'telephony.queues'

const manifest: AppManifest = {
  id: 'telephony',
  feature: 'telephony.enabled',
  opensReadOnly: true,
  routePrefixes: ['/calls'],
  rail: [{ id: 'telephony', labelKey: 'telephony.title', icon: 'i-lucide-phone', to: '/calls', order: 110 }],
  nav: [
    { to: '/calls', labelKey: 'telephony.nav.calls', icon: 'i-lucide-phone-call', shortcut: '', capability: 'telephony.use' },
    { to: '/calls/routing', labelKey: 'telephony.routing.title', icon: 'i-lucide-phone-forwarded', shortcut: '', capability: 'telephony.use' },
    { to: '/calls/reports', labelKey: 'telephony.reports.title', icon: 'i-lucide-chart-column', shortcut: '', capability: 'telephony.supervise', feature: QUEUES_FEATURE },
    { to: '/calls/agents', labelKey: 'telephony.agent.title', icon: 'i-lucide-headset', shortcut: '', capability: 'telephony.supervise', feature: QUEUES_FEATURE },
  ],
  appCard: { category: 'sales', plan: 'addon' },
  contextLinks: () => [
    { id: 'telephony-calls', labelKey: 'telephony.nav.calls', icon: 'i-lucide-phone-call', to: '/calls', capability: 'telephony.use' },
    { id: 'telephony-routing', labelKey: 'telephony.routing.title', icon: 'i-lucide-phone-forwarded', to: '/calls/routing', capability: 'telephony.use' },
    { id: 'telephony-reports', labelKey: 'telephony.reports.title', icon: 'i-lucide-chart-column', to: '/calls/reports', capability: 'telephony.supervise', feature: QUEUES_FEATURE },
    { id: 'telephony-agents', labelKey: 'telephony.agent.title', icon: 'i-lucide-headset', to: '/calls/agents', capability: 'telephony.supervise', feature: QUEUES_FEATURE },
  ],
  landing: [{ path: '/calls', capability: 'telephony.use' }],
  isNavActive: (path, target) => {
    if (target === '/calls/reports' && path.startsWith('/calls/report-schedules/')) return true
    if (target === '/calls' && (['/calls/agents', '/calls/reports', '/calls/routing'].includes(path) || path.startsWith('/calls/report-schedules/'))) return false
    return undefined
  },
  routeCapabilities: [
    { pattern: /^\/settings\/apps\/telephony\/ivr$/, capability: 'telephony.manage', feature: 'telephony.ivr' },
    { pattern: /^\/calls\/report-schedules\/(?:new|[^/]+\/edit)$/, capability: 'telephony.supervise', feature: QUEUES_FEATURE },
    { pattern: /^\/calls\/reports$/, capability: 'telephony.supervise', feature: QUEUES_FEATURE },
    { pattern: /^\/calls\/agents$/, capability: 'telephony.supervise', feature: QUEUES_FEATURE },
    { pattern: /^\/calls(?:\/|$)/, capability: 'telephony.use' },
    { pattern: /^\/settings\/apps\/telephony\/lines\/(?:new|[^/]+\/edit)$/, capability: 'telephony.manage' },
    { pattern: /^\/settings\/apps\/telephony\/queues\/(?:new|[^/]+\/edit)$/, capability: 'telephony.manage', feature: QUEUES_FEATURE },
  ],
  callChip: {
    capability: 'telephony.use',
    load: () => import('../../composables/telephony/createCallChip'),
  },
  settings: {
    id: 'telephony',
    labelKey: 'telephony.title',
    icon: 'i-lucide-phone',
    to: '/settings/apps/telephony',
    domain: 'telephony-appointments',
    tint: 'violet',
    parts: [
      { id: 'lines', labelKey: 'telephony.settings.lines', icon: 'i-lucide-cable', capability: 'telephony.manage' },
      { id: 'extensions', labelKey: 'telephony.settings.extensions', icon: 'i-lucide-headset', capability: 'telephony.manage' },
      { id: 'businessHours', labelKey: 'telephony.hours.title', icon: 'i-lucide-calendar-clock', capability: 'telephony.manage', feature: 'telephony.ivr' },
      { id: 'ivr', labelKey: 'telephony.ivr.title', icon: 'i-lucide-workflow', capability: 'telephony.manage', feature: 'telephony.ivr' },
      { id: 'recording', labelKey: 'telephony.settings.recording', icon: 'i-lucide-mic', capability: 'telephony.manage' },
      { id: 'queues', labelKey: 'telephony.settings.queues', icon: 'i-lucide-users', capability: 'telephony.manage', feature: QUEUES_FEATURE },
      { id: 'queueSettings', labelKey: 'telephony.settings.queueSettings', icon: 'i-lucide-sliders-horizontal', capability: 'telephony.manage', feature: QUEUES_FEATURE },
      { id: 'breakReasons', labelKey: 'telephony.settings.breakReasons', icon: 'i-lucide-coffee', capability: 'telephony.manage', feature: QUEUES_FEATURE },
    ],
    groups: [
      { id: 'telephony', labelKey: 'settings.domains.telephony-appointments.tabs.telephony', parts: ['lines', 'extensions', 'ivr', 'queues'] },
      { id: 'settings', labelKey: 'settings.domains.telephony-appointments.tabs.settings', parts: ['businessHours', 'recording', 'queueSettings', 'breakReasons'] },
    ],
  },
}
export default manifest

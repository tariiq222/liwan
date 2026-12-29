import type { AppManifest } from '~/modules/types'

/**
 * The platform centre: where the vendor's staff read the workspaces, operations, backups, health, releases and audit of the
 * control plane. It is registered by this layer's plugin (`app/plugins/00.platform-center.ts`), so it exists only in a build that
 * extends the layer. Its capabilities are the Odoo keys of `liwan_platform_center` (`platform_center.<Platform API name>`).
 */
const PREFIX = '/platform-center'
const cap = (name: string) => `platform_center.${name}`
// The index holds two sections, service health and the attention list; either one's capability opens it.
const INDEX = { capability: cap('health.read'), anyCapabilities: [cap('workspaces.read')] }

const CUSTOMERS = { to: `${PREFIX}/customers`, labelKey: 'platformCenter.nav.customers', icon: 'i-lucide-contact-round', capability: cap('workspaces.read') } as const

const manifest: AppManifest = {
  id: 'platform-center',
  feature: 'platform_center.enabled',
  routePrefixes: [PREFIX],
  rail: [{ id: 'platform-center', labelKey: 'platformCenter.title', icon: 'i-lucide-server-cog', to: PREFIX, order: 900 }],
  nav: [
    { to: PREFIX, labelKey: 'platformCenter.nav.health', icon: 'i-lucide-activity', shortcut: '', ...INDEX },
    { ...CUSTOMERS, shortcut: '' },
    { to: `${PREFIX}/workspaces`, labelKey: 'platformCenter.nav.workspaces', icon: 'i-lucide-building-2', shortcut: '', capability: cap('workspaces.read') },
    { to: `${PREFIX}/operations`, labelKey: 'platformCenter.nav.operations', icon: 'i-lucide-workflow', shortcut: '', capability: cap('workspaces.read') },
    { to: `${PREFIX}/backups`, labelKey: 'platformCenter.nav.backups', icon: 'i-lucide-database-backup', shortcut: '', capability: cap('backups.read') },
    { to: `${PREFIX}/releases`, labelKey: 'platformCenter.nav.releases', icon: 'i-lucide-rocket', shortcut: '', capability: cap('releases.read') },
    { to: `${PREFIX}/audit`, labelKey: 'platformCenter.nav.audit', icon: 'i-lucide-scroll-text', shortcut: '', capability: cap('audit.read') },
  ],
  contextLinks: () => [
    { id: 'health', labelKey: 'platformCenter.nav.health', icon: 'i-lucide-activity', to: PREFIX, ...INDEX, exact: true },
    { id: 'customers', ...CUSTOMERS },
    { id: 'workspaces', labelKey: 'platformCenter.nav.workspaces', icon: 'i-lucide-building-2', to: `${PREFIX}/workspaces`, capability: cap('workspaces.read') },
    { id: 'operations', labelKey: 'platformCenter.nav.operations', icon: 'i-lucide-workflow', to: `${PREFIX}/operations`, capability: cap('workspaces.read') },
    { id: 'backups', labelKey: 'platformCenter.nav.backups', icon: 'i-lucide-database-backup', to: `${PREFIX}/backups`, capability: cap('backups.read') },
    { id: 'releases', labelKey: 'platformCenter.nav.releases', icon: 'i-lucide-rocket', to: `${PREFIX}/releases`, capability: cap('releases.read') },
    { id: 'audit', labelKey: 'platformCenter.nav.audit', icon: 'i-lucide-scroll-text', to: `${PREFIX}/audit`, capability: cap('audit.read') },
  ],
  landing: [
    { path: PREFIX, ...INDEX },
    { path: `${PREFIX}/workspaces`, capability: cap('workspaces.read') },
    { path: `${PREFIX}/operations`, capability: cap('workspaces.read') },
    { path: `${PREFIX}/backups`, capability: cap('backups.read') },
    { path: `${PREFIX}/releases`, capability: cap('releases.read') },
    { path: `${PREFIX}/audit`, capability: cap('audit.read') },
  ],
  routeCapabilities: [
    { pattern: /^\/platform-center\/customers(?:\/|$)/, capability: CUSTOMERS.capability, requiredCapabilities: ['customers.read'] },
    { pattern: /^\/platform-center\/workspaces\/support(?:\/|$)/, capability: cap('workspaces.read'), requiredCapabilities: [cap('workspaces.support.enter')] },
    { pattern: /^\/platform-center\/workspaces(?:\/|$)/, capability: cap('workspaces.read') },
    { pattern: /^\/platform-center\/operations(?:\/|$)/, capability: cap('workspaces.read') },
    { pattern: /^\/platform-center\/backups(?:\/|$)/, capability: cap('backups.read') },
    { pattern: /^\/platform-center\/releases(?:\/|$)/, capability: cap('releases.read') },
    { pattern: /^\/platform-center\/audit(?:\/|$)/, capability: cap('audit.read') },
    { pattern: /^\/platform-center$/, ...INDEX, match: 'any' },
  ],
}
export default manifest

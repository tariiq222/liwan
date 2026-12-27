import type { AppManifest } from '../types'

// Healthcare: the tenant buys it as its own application behind `healthcare.enabled`. Its landing page opens to
// `healthcare.patients.read`, which shows no clinical content.
const manifest: AppManifest = {
  id: 'healthcare',
  feature: 'healthcare.enabled',
  routePrefixes: ['/healthcare'],
  rail: [{ id: 'healthcare', labelKey: 'healthcare.title', icon: 'i-lucide-stethoscope', to: '/healthcare', order: 150 }],
  nav: [
    { to: '/healthcare', labelKey: 'healthcare.nav.patients', icon: 'i-lucide-stethoscope', shortcut: '', capability: 'healthcare.patients.read' },
  ],
  appCard: { category: 'team', plan: 'addon' },
  contextLinks: () => [
    { id: 'healthcare-patients', labelKey: 'healthcare.nav.patients', icon: 'i-lucide-users', to: '/healthcare', capability: 'healthcare.patients.read' },
  ],
  landing: [{ path: '/healthcare', capability: 'healthcare.patients.read' }],
  routeCapabilities: [{ pattern: /^\/healthcare(?:\/|$)/, capability: 'healthcare.patients.read' }],
}
export default manifest

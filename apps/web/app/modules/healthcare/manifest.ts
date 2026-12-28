import type { AppManifest, AppSettingsPart } from '../types'

// Any healthcare capability reads the settings; `healthcare.settings.manage` changes them.
const SETTINGS_VIEWERS = [
  'healthcare.patients.manage', 'healthcare.encounters.manage', 'healthcare.records.read', 'healthcare.records.write',
  'healthcare.records.confidential', 'healthcare.records.break_glass', 'healthcare.records.export',
  'healthcare.prescriptions.sign', 'healthcare.audit.read', 'healthcare.settings.manage',
]
const card = (id: string, icon: AppSettingsPart['icon']): AppSettingsPart => ({
  id, labelKey: `healthcare.settings.sections.${id}.title`, icon, capability: 'healthcare.patients.read', anyCapabilities: SETTINGS_VIEWERS,
})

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
  settings: {
    id: 'healthcare', labelKey: 'healthcare.title', icon: 'i-lucide-stethoscope', to: '/settings/apps/healthcare',
    domain: 'healthcare', tint: 'teal',
    parts: [
      card('patient-file', 'i-lucide-folder-open'),
      card('confidentiality', 'i-lucide-lock'),
      card('encounters', 'i-lucide-calendar-check'),
      card('practitioners', 'i-lucide-user-check'),
      card('prescriptions', 'i-lucide-pill'),
      // The switches are readable by the settings capability only.
      { id: 'branch-access', labelKey: 'healthcare.settings.sections.branch-access.title', icon: 'i-lucide-git-branch', capability: 'healthcare.settings.manage' },
    ],
    groups: [
      { id: 'file', labelKey: 'healthcare.settings.tabs.file', parts: ['patient-file', 'confidentiality'] },
      { id: 'care', labelKey: 'healthcare.settings.tabs.care', parts: ['encounters', 'practitioners', 'prescriptions'] },
      { id: 'settings', labelKey: 'healthcare.settings.tabs.settings', parts: ['branch-access'] },
    ],
  },
  contextLinks: () => [
    { id: 'healthcare-patients', labelKey: 'healthcare.nav.patients', icon: 'i-lucide-users', to: '/healthcare', capability: 'healthcare.patients.read' },
  ],
  landing: [{ path: '/healthcare', capability: 'healthcare.patients.read' }],
  routeCapabilities: [{ pattern: /^\/healthcare(?:\/|$)/, capability: 'healthcare.patients.read' }],
}
export default manifest

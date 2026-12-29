import { CrmBellKindSchema } from '@liwan/contracts'
import { crmBellTitleInApp } from '../../utils/crmBell'
import type { AppManifest } from '../types'
import { crmAppCard } from './appCard'
import { opportunitiesSearch } from './search'
import { crmSidebar, IMPORT_FEATURE } from './sidebar'

const manifest: AppManifest = {
  id: 'crm',
  feature: 'crm.enabled',
  routePrefixes: ['/crm'],
  sidebar: crmSidebar,
  // An opportunity lists its quotations (the Sales bridge): a quotation opened from it goes back to it.
  recordListSources: [{ pattern: /^\/crm\/opportunities\/[1-9]\d*$/, capability: 'crm.leads.read' }],
  rail: [{ id: 'crm', labelKey: 'nav.crm', icon: 'i-lucide-handshake', to: '/crm', order: 85 }],
  nav: [
    { to: '/crm', labelKey: 'crm.nav.dashboard', icon: 'i-lucide-layout-dashboard', shortcut: 'x', capability: 'crm.leads.read' },
    { to: '/crm/opportunities', labelKey: 'crm.nav.opportunities', icon: 'i-lucide-handshake', shortcut: '', capability: 'crm.leads.read' },
    { to: '/crm/imports', labelKey: 'crm.nav.imports', icon: 'i-lucide-file-up', shortcut: '', capability: 'crm.leads.import', feature: IMPORT_FEATURE },
  ],
  settings: {
    id: 'crm', labelKey: 'nav.crm', icon: 'i-lucide-handshake', to: '/settings/apps/crm',
    domain: 'sales-customers', tint: 'blue',
    parts: [
      { id: 'preset', labelKey: 'crm.settings.preset.title', icon: 'i-lucide-wand-sparkles', capability: 'crm.settings.read' },
      { id: 'terms', labelKey: 'crm.settings.terms.title', icon: 'i-lucide-spell-check', capability: 'crm.settings.read' },
      { id: 'customFields', labelKey: 'crm.settings.customFields.title', icon: 'i-lucide-list-plus', capability: 'crm.settings.read' },
      { id: 'followup', labelKey: 'crm.settings.followup.title', icon: 'i-lucide-phone-forwarded', capability: 'crm.settings.read' },
      { id: 'distribution', labelKey: 'crm.settings.distribution.title', icon: 'i-lucide-shuffle', capability: 'crm.settings.read' },
      { id: 'privacy', labelKey: 'crm.settings.privacy.title', icon: 'i-lucide-shield-check', capability: 'crm.settings.read' },
      { id: 'pricing', labelKey: 'crm.settings.pricing.title', icon: 'i-lucide-percent', capability: 'crm.settings.read' },
      { id: 'packages', labelKey: 'crm.settings.packages.title', icon: 'i-lucide-package', capability: 'crm.settings.read' },
      { id: 'stages', labelKey: 'crm.settings.stages.title', icon: 'i-lucide-columns-3', capability: 'crm.settings.read' },
      { id: 'outcomes', labelKey: 'crm.settings.outcomes.title', icon: 'i-lucide-phone-call', capability: 'crm.settings.read' },
      { id: 'lostReasons', labelKey: 'crm.settings.lostReasons.title', icon: 'i-lucide-circle-x', capability: 'crm.settings.read' },
      { id: 'sources', labelKey: 'crm.settings.sources.title', icon: 'i-lucide-radio-tower', capability: 'crm.settings.read' },
      { id: 'intakes', labelKey: 'crm.settings.intakes.title', icon: 'i-lucide-inbox', capability: 'crm.settings.read' },
    ],
    // The page's tabs; the preset card sits above them, since it sets values across the others.
    groups: [
      { id: 'basics', labelKey: 'crm.settings.groups.basics', parts: ['terms', 'customFields'] },
      { id: 'workflow', labelKey: 'crm.settings.groups.workflow', parts: ['followup', 'distribution', 'stages', 'outcomes', 'lostReasons', 'sources'] },
      { id: 'intake', labelKey: 'crm.settings.groups.intake', parts: ['intakes'] },
      { id: 'sales', labelKey: 'crm.settings.groups.sales', parts: ['pricing', 'packages'] },
      { id: 'privacy', labelKey: 'crm.settings.groups.privacy', parts: ['privacy'] },
    ],
  },
  contextLinks: () => [
    { id: 'new-opportunity', labelKey: 'crm.newOpportunity', icon: 'i-lucide-plus', to: '/crm/opportunities/new', capability: 'crm.leads.read', anyCapabilities: ['crm.leads.work', 'crm.leads.assign'], pinned: true },
    { id: 'crm-dashboard', labelKey: 'crm.nav.dashboard', icon: 'i-lucide-layout-dashboard', to: '/crm', capability: 'crm.leads.read', exact: true },
    { id: 'crm-opportunities', labelKey: 'crm.nav.opportunities', icon: 'i-lucide-handshake', to: '/crm/opportunities', capability: 'crm.leads.read' },
    { id: 'crm-imports', labelKey: 'crm.nav.imports', icon: 'i-lucide-file-up', to: '/crm/imports', capability: 'crm.leads.import', feature: IMPORT_FEATURE },
  ],
  landing: [{ path: '/crm', capability: 'crm.leads.read' }],
  appCard: crmAppCard,
  search: [opportunitiesSearch],
  commands: [
    { id: 'crm.new-opportunity', labelKey: 'crm.newOpportunity', icon: 'i-lucide-handshake', to: '/crm/opportunities/new', capability: 'crm.leads.read' },
    { id: 'crm.import', labelKey: 'crm.imports.new', icon: 'i-lucide-file-up', to: '/crm/imports/new', capability: 'crm.leads.import' },
  ],
  routeCapabilities: [
    // Both keys create an opportunity (work for oneself, assign for anyone); the route also needs the read every CRM page needs.
    { pattern: /^\/crm\/opportunities\/new$/, capability: 'crm.leads.read', anyCapabilities: ['crm.leads.work', 'crm.leads.assign'] },
    { pattern: /^\/crm\/imports\/new$/, capability: 'crm.leads.import', feature: IMPORT_FEATURE },
    { pattern: /^\/crm\/imports(?:\/|$)/, capability: 'crm.leads.import', feature: IMPORT_FEATURE },
    // The view log page and its API need the audit key alone.
    { pattern: /^\/crm\/audit$/, capability: 'crm.audit.read' },
    { pattern: /^\/crm(?:\/|$)/, capability: 'crm.leads.read' },
  ],
  bell: {
    capabilities: ['crm.leads.read'],
    kinds: CrmBellKindSchema.options.map(kind => ({ kind, href: row => (typeof row.opportunity_id === 'number' ? `/crm/opportunities/${row.opportunity_id}` : row.kind === 'crm.sales_review' ? '/crm/opportunities#sales-review' : null), title: row => crmBellTitleInApp(row) })),
  },
}
export default manifest

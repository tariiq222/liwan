import { createHash } from 'node:crypto'
import { canonicalJson } from './calendar.js'
import { parseCatalogTiers } from './feature-descriptor.js'
import type { CatalogApplication, CatalogFeature, CatalogRelease } from './types.js'

type SolutionTier = {
  id: string; name?: string; modules?: string[]; features?: string[]; sellable?: boolean
  /** The tier's module features, mirrored from the feature registry (tools/catalog_check.py proves they agree). */
  feature_modules?: Record<string, { parent: string; requires?: string[] }>
}
type Solution = { schema_version?: unknown; descriptor_grammar?: unknown; base_modules?: string[]; tiers: SolutionTier[] }

const NAMES: Record<string, [string, string]> = {
  core: ['المنصة', 'Platform'],
  projects: ['المشاريع', 'Projects'],
  people: ['الموارد البشرية', 'People'],
  messaging: ['المحادثات', 'Messaging'],
  crm: ['إدارة العملاء', 'CRM'],
  inbox: ['رسائل العملاء', 'Customer Messages'],
  finance: ['المالية', 'Finance'],
  appointments: ['المواعيد', 'Appointments'],
  sales: ['المبيعات', 'Sales'],
  helpdesk: ['الدعم الفني', 'Support Desk'],
  telephony: ['الاتصالات', 'Telephony'],
  inventory: ['المخزون', 'Inventory'],
  subscriptions: ['الاشتراكات', 'Subscriptions'],
  healthcare: ['الرعاية الصحية', 'Healthcare'],
  queue: ['صفوف الانتظار', 'Queue'],
}
const ENFORCEMENT: Record<string, string[]> = {
  'users.limit': ['liwan_platform.res_users.users.limit'],
  'storage.limit_mb': ['liwan_platform.ir_attachment.storage.limit_mb'],
  'branches.extra_limit': ['liwan_platform.tenant_profile._liwan_apply_branches'],
  'pmo.enabled': ['liwan_api.requires_feature:pmo.enabled'],
  'meetings.enabled': ['liwan_api.requires_feature:meetings.enabled'],
  'projects.max_projects': ['liwan_pmo.project_project._liwan_claim_projects'],
  'hr.enabled': ['liwan_api.requires_feature:hr.enabled'],
  'chat.enabled': ['liwan_api.requires_feature:chat.enabled'],
}
/** An application's `<app>.enabled` key is gated by the shared feature check unless an entry above says otherwise. */
export function enforcementRefs(key: string): string[] {
  const explicit = ENFORCEMENT[key]
  if (explicit) return explicit
  return /^[a-z][a-z0-9_]*\.enabled$/.test(key) ? [`liwan_api.requires_feature:${key}`] : []
}
const PLATFORM_EXTRA = ['branches.extra_limit']

export function catalogApplicationsFromSolution(solution: Solution, _version: string): CatalogApplication[] {
  void _version
  // One shared parse validates structure, schema version and every composed
  // descriptor (kind-aware required platform keys) before anything is emitted.
  const parsed = parseCatalogTiers(solution)
  const base = [...(solution.base_modules ?? [])].sort()
  return solution.tiers.map((tier, index) => {
    const core = tier.id === 'core'
    // A new application is named by its catalog tier until it ships translations (Phase 4).
    const [name_ar, name_en] = NAMES[tier.id] ?? [tier.name || tier.id, tier.name || tier.id]
    const own = parsed.tiers[index]!.own
    // Schema-2 catalogs declare the platform limit themselves; do not duplicate it.
    const extra = core ? PLATFORM_EXTRA.filter(spec => !own.some(d => d.key === spec)) : []
    const specs: Array<{ kind: 'boolean' | 'limit'; key: string; ceiling?: number }> = [
      ...own.map(d => ({ kind: d.kind, key: d.key, ...(typeof d.value === 'number' ? { ceiling: d.value } : {}) })),
      ...extra.map(key => ({ kind: 'limit' as const, key })),
    ]
    return {
      id: tier.id, name_ar, name_en,
      modules: [...new Set([...(core ? base : []), ...(tier.modules ?? [])])].sort(),
      requires_apps: [], conflicts_with_apps: [], selectable: !core,
      // Emitted only when the tier declares it. A catalog that predates the flag keeps its artifact digest byte for
      // byte; whether such a catalog may still be published is a separate question the control plane answers.
      ...(typeof tier.sellable === 'boolean' ? { sellable: tier.sellable } : {}),
      features: specs.map(({ kind, key, ceiling }): CatalogFeature => ({
        key, kind, selectable: kind === 'boolean' && !core, requires: tier.feature_modules?.[key]?.requires ?? [], enforcement_refs: enforcementRefs(key),
        // Emitted only when the catalog declares them; never defaulted, so an older catalog keeps its artifact digest.
        ...(tier.feature_modules?.[key] ? { parent: tier.feature_modules[key].parent } : {}),
        ...(ceiling !== undefined ? { ceiling } : {}),
      })),
    }
  })
}

const uniqSorted = (a: string[]) => [...new Set(a)].sort()
export function normalizeRelease(release: CatalogRelease): CatalogRelease {
  return {
    ...release,
    base_modules: release.base_modules ? uniqSorted(release.base_modules) : undefined,
    applications: [...release.applications].sort((a, b) => a.id.localeCompare(b.id)).map(app => ({
      ...app, modules: uniqSorted(app.modules), requires_apps: uniqSorted(app.requires_apps),
      conflicts_with_apps: uniqSorted(app.conflicts_with_apps),
      features: [...app.features].sort((a, b) => a.key.localeCompare(b.key)).map(f => ({
        ...f, requires: uniqSorted(f.requires), enforcement_refs: uniqSorted(f.enforcement_refs),
      })),
    })),
  }
}
export function catalogDigest(release: CatalogRelease): string {
  return createHash('sha256').update(canonicalJson(normalizeRelease(release))).digest('hex')
}

import type { SubscriptionSetLines } from '@liwan/contracts'
import { sameLimits, type LimitMap } from './moduleLimits.ts'

/** Subscription module choices are distinct from the observed workspace policy. */
export type ModuleDefinition = { key: string; parent: string; requires: string[] }
type ChoiceLine = { options?: unknown; id?: number; product_code?: string | null }
export type ModuleChoice = { mode: 'whole' | 'selected' | 'unsupported'; keys: string[] }
export function moduleChoice(line: ChoiceLine): ModuleChoice {
  if (line.options == null) return { mode: 'whole', keys: [] }
  if (!Array.isArray(line.options) || line.options.some(key => typeof key !== 'string' || !key || key !== key.trim()) || new Set(line.options).size !== line.options.length) return { mode: 'unsupported', keys: [] }
  return { mode: 'selected', keys: [...line.options].sort() }
}

/** Unknown or cyclic requirements cannot safely become a replacement selection. */
export function moduleClosure(keys: string[], modules: ModuleDefinition[]): string[] | null {
  const catalog = new Map(modules.map(module => [module.key, module]))
  if (catalog.size !== modules.length) return null
  const selected = new Set<string>()
  const visiting = new Set<string>()
  function visit(key: string): boolean {
    if (selected.has(key)) return true
    const module = catalog.get(key)
    if (!module || visiting.has(key)) return false
    visiting.add(key)
    for (const dependency of module.requires) if (dependency !== module.parent && !visit(dependency)) return false
    visiting.delete(key)
    selected.add(key)
    return true
  }
  return keys.every(visit) ? [...selected].sort() : null
}

export function moduleChange(keys: string[], key: string, enabled: boolean, modules: ModuleDefinition[]): string[] | null {
  if (!modules.some(module => module.key === key)) return null
  if (enabled) return moduleClosure([...keys, key], modules)
  const removed = new Set([key])
  let previous = 0
  while (previous !== removed.size) {
    previous = removed.size
    for (const module of modules) if (module.requires.some(dependency => removed.has(dependency))) removed.add(module.key)
  }
  return moduleClosure(keys.filter(value => !removed.has(value)), modules)
}

export function moduleRows(line: ChoiceLine, modules: ModuleDefinition[], delivered: Record<string, unknown> | null) {
  const choice = moduleChoice(line)
  return modules.map(module => ({ ...module, chosen: choice.mode === 'unsupported' ? null : choice.mode === 'whole' || choice.keys.includes(module.key), delivered: typeof delivered?.[module.key] === 'boolean' ? delivered[module.key] as boolean : null }))
}

type SubscriptionGate = { id: number; revision: number; status: string }
type StateGate = { subscription_id: number; revision: number; source: string | null; mapping_available: boolean; module_catalog: unknown }
export function moduleReadOnlyReason(subscription: SubscriptionGate, state: StateGate | null, authorized: boolean, supported: boolean) {
  if (!authorized) return 'permission'
  if (!state) return 'unavailable'
  if (state.subscription_id !== subscription.id || state.revision !== subscription.revision) return 'mismatch'
  if (state.source !== 'billing_source') return 'source'
  if (!state.mapping_available || !state.module_catalog) return 'unavailable'
  if (!supported) return 'contract'
  if (subscription.status !== 'active' && subscription.status !== 'founding') return 'status'
  return null
}

type DraftLine = ChoiceLine & { id: number; product_id: number; quantity: number; unit_price: number; free_until: string | null; limits?: LimitMap }
/** `limitChanges` holds full replacement maps. A line whose limits are unchanged leaves them out, which keeps what is stored. */
export function moduleDraftLines(lines: DraftLine[], changes: ReadonlyMap<number, string[]>, limitChanges: ReadonlyMap<number, LimitMap> = new Map()) {
  return lines.map(line => {
    const body: { product_id: number; quantity: number; unit_price: number; free_until: string | null; options?: string[] | null; limits?: LimitMap } = { product_id: line.product_id, quantity: line.quantity, unit_price: line.unit_price, free_until: line.free_until }
    if (changes.has(line.id)) body.options = [...changes.get(line.id)!]
    else if (line.options !== undefined) {
      const choice = moduleChoice(line)
      if (choice.mode === 'unsupported') throw new Error('Unsupported module choice')
      body.options = line.options === null ? null : [...choice.keys]
    }
    const limits = limitChanges.get(line.id)
    if (limits && !sameLimits(limits, line.limits ?? {})) body.limits = { ...limits }
    return body
  })
}

type ParseSchema = { safeParse: (value: unknown) => { success: boolean; data?: unknown } }
function record(value: unknown): Record<string, unknown> | null { return value !== null && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : null }
/** Both schemas must preserve empty and nonempty choices and limits; stripping either is unsafe. */
export function moduleContractSupported(readSchema: ParseSchema, writeSchema: ParseSchema, line: Record<string, unknown>, review: Pick<SubscriptionSetLines, 'expected_revision' | 'expected_lines'>): boolean {
  return [{ options: [], limits: {} }, { options: ['module.probe'], limits: { 'limit.probe': 1 } }].every(probe => {
    const read = readSchema.safeParse({ ...line, ...probe })
    const write = writeSchema.safeParse({ ...review, reason: 'Module choice', lines: [{ product_id: line.product_id, quantity: line.quantity, unit_price: line.unit_price, free_until: line.free_until, ...probe }] })
    const writtenLines = record(write.data)?.lines
    const kept = [record(read.data), Array.isArray(writtenLines) ? record(writtenLines[0]) : null]
    const written = record(write.data)
    return read.success && write.success && written?.expected_revision === review.expected_revision
      && JSON.stringify(written.expected_lines) === JSON.stringify(review.expected_lines)
      && kept.every(parsed => JSON.stringify([parsed?.options, parsed?.limits]) === JSON.stringify([probe.options, probe.limits]))
  })
}
type ModuleApplication = { id: string; name_ar: string; name_en: string; modules: ModuleDefinition[]; limits: string[] }
type MappedState = { product_lines: { product_code: string; quantity: number; kind: string | null; application: string | null }[]; module_catalog: { applications: ModuleApplication[] } | null }
export function moduleApplication(line: { product_code: string | null; quantity: number }, state: MappedState | null): ModuleApplication | null {
  if (!line.product_code || !state) return null
  const matches = state.product_lines.filter(mapped => mapped.product_code === line.product_code)
  if (matches.length !== 1 || matches[0]!.quantity !== line.quantity || matches[0]!.kind !== 'app') return null
  const apps = state.module_catalog?.applications.filter(app => app.id === matches[0]!.application) ?? []
  return apps.length === 1 ? apps[0]! : null
}
type RegistryPreset = { id: string; label_ar: string; label_en: string; features: string[] }
type RegistryFeature = { key: string; type: string; parent: string | null; requires: string[]; label_ar: string | null; label_en: string | null; off_warning_ar: string | null; off_warning_en: string | null; presets: RegistryPreset[] }
export function moduleRegistry(modules: ModuleDefinition[], registry: RegistryFeature[]) {
  const labels: Record<string, { ar: string; en: string }> = Object.create(null)
  const warnings: Record<string, { ar: string; en: string }> = Object.create(null)
  const matched = new Set<string>()
  for (const module of modules) {
    const candidates = registry.filter(feature => feature.key === module.key && feature.type === 'boolean' && feature.parent === module.parent && JSON.stringify([...feature.requires].sort()) === JSON.stringify([...module.requires].sort()))
    if (candidates.length !== 1) continue
    matched.add(module.key)
    const feature = candidates[0]!
    if (feature.label_ar && feature.label_en) labels[module.key] = { ar: feature.label_ar, en: feature.label_en }
    if (feature.off_warning_ar && feature.off_warning_en) warnings[module.key] = { ar: feature.off_warning_ar, en: feature.off_warning_en }
  }
  const parents = new Set(modules.map(module => module.parent))
  const roots = registry.filter(feature => parents.size === 1 && parents.has(feature.key) && feature.type === 'boolean' && feature.parent === null)
  const presets = roots.length === 1 ? roots[0]!.presets.filter(preset => preset.features.length > 0 && preset.features.every(key => matched.has(key)) && moduleClosure(preset.features, modules)?.every(key => matched.has(key))) : []
  return { labels, warnings, presets }
}
type SubscriptionSnapshot = { id: number; revision: number; customer: { id: number }; lines: unknown[] }
export function moduleSubscriptionCurrent(captured: SubscriptionSnapshot, current: SubscriptionSnapshot): boolean {
  return captured.id === current.id && captured.customer.id === current.customer.id && captured.revision === current.revision && JSON.stringify(captured.lines) === JSON.stringify(current.lines)
}

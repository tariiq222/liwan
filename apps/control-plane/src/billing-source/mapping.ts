import { createHash } from 'node:crypto'
import { readFileSync } from 'node:fs'
import type { PoolClient } from 'pg'
import { z } from 'zod'
import { capacityMapSchema } from '@liwan/commercial-contracts'
import type { SubscriptionSnapshot } from '../events/catalogue.js'

const fingerprints = new WeakMap<BillingSourceMapping, string>()

/** A short digest of the whole mapping: it changes with any edit of the operator file, so a retry count can tell one mapping from the next. */
export function mappingFingerprint(mapping: BillingSourceMapping): string {
  let fingerprint = fingerprints.get(mapping)
  if (!fingerprint) {
    fingerprint = createHash('sha256').update(JSON.stringify(mapping)).digest('hex').slice(0, 16)
    fingerprints.set(mapping, fingerprint)
  }
  return fingerprint
}

/** What every function of this folder needs besides its database client: the operator mapping and the clock. */
export type BillingSourceContext = { mapping: BillingSourceMapping; now: () => Date }
export type Queryable = Pick<PoolClient, 'query'>

const count = z.int().min(0)
const perUnit = z.int().min(1)

/** What one product code of the Liwan instance means to the entitlement (README section 4). */
const productSchema = z.discriminatedUnion('kind', [
  z.strictObject({ kind: z.literal('app'), app: z.string().min(1) }),
  z.strictObject({ kind: z.literal('ignored') }),
  z.strictObject({ kind: z.literal('users'), per_unit: perUnit }),
  z.strictObject({ kind: z.literal('branches'), per_unit: perUnit }),
  z.strictObject({ kind: z.literal('storage'), mb_per_unit: perUnit }),
  z.strictObject({ kind: z.literal('ai_pack'), units_per_unit: perUnit }),
  z.strictObject({ kind: z.literal('storage_pack'), mb_per_unit: perUnit }),
])
export type MappedProduct = z.infer<typeof productSchema>

/** The operator mapping file (`LIWAN_BILLING_SOURCE_MAPPING`). Strict: an unknown key is an error, never ignored. */
export const billingSourceMappingSchema = z.strictObject({
  version: z.literal(1),
  base: z.strictObject({ users: count, storage_mb: count, extra_branches: count }),
  platform_limits: capacityMapSchema,
  products: z.record(z.string().min(1), productSchema),
})
export type BillingSourceMapping = z.infer<typeof billingSourceMappingSchema>

/** Reads and validates the mapping file. The error names the invalid paths, never a value of the file. */
export function loadMapping(path: string): BillingSourceMapping {
  let raw: unknown
  try {
    raw = JSON.parse(readFileSync(path, 'utf8'))
  } catch {
    throw new Error('billing source mapping file is unreadable or not JSON')
  }
  const parsed = billingSourceMappingSchema.safeParse(raw)
  if (!parsed.success) throw new Error(`billing source mapping is invalid at ${parsed.error.issues.map(issue => issue.path.join('.') || '(root)').join(', ')}`)
  return parsed.data
}

/** The modules one line chose and the limits it overrides (undefined when it carries none) and the application it buys, null for a line that buys none. */
export type LineChoice = { app: string | null; options: readonly string[] | undefined; limits: Readonly<Record<string, number>> | undefined }
/** What the lines of one snapshot add up to; `unmapped` holds the codes that grant nothing and block the entitlement. */
export type MappedLines = { apps: string[]; choices: LineChoice[]; users: number; storageMb: number; extraBranches: number }
export type LineMapping = { mapped: MappedLines; unmapped: string[] }

/** The union of the options of each application's lines. An application none of whose lines carries options has no entry: it is granted whole. */
export function optionsByApp(lines: readonly LineChoice[]): Map<string, string[]> {
  const chosen = new Map<string, string[]>()
  for (const { app, options } of lines) if (app !== null && options) chosen.set(app, [...chosen.get(app) ?? [], ...options])
  return chosen
}

type Line = SubscriptionSnapshot['lines'][number]

/**
 * Every line counts. An application line grants the application (its quantity is not read); users, storage and branches add
 * `quantity * per_unit` to the base. A pack code on a subscription line grants nothing and counts as unmapped there.
 * The options and limits of every line are carried as they came: the release compiler, which knows the catalog, judges them.
 */
export function mapLines(mapping: BillingSourceMapping, lines: readonly Pick<Line, 'product_code' | 'quantity' | 'options' | 'limits'>[]): LineMapping {
  const apps = new Set<string>()
  const unmapped = new Set<string>()
  const mapped: MappedLines = { apps: [], choices: [], users: mapping.base.users, storageMb: mapping.base.storage_mb, extraBranches: mapping.base.extra_branches }
  for (const { product_code, quantity, options, limits } of lines) {
    const product = Object.hasOwn(mapping.products, product_code) ? mapping.products[product_code]! : undefined
    mapped.choices.push({ app: product?.kind === 'app' ? product.app : null, options, limits })
    switch (product?.kind) {
      case 'app': apps.add(product.app); break
      case 'ignored': break
      case 'users': mapped.users += quantity * product.per_unit; break
      case 'branches': mapped.extraBranches += quantity * product.per_unit; break
      case 'storage': mapped.storageMb += quantity * product.mb_per_unit; break
      default: unmapped.add(product_code)
    }
  }
  mapped.apps = [...apps].sort()
  return { mapped, unmapped: [...unmapped].sort() }
}

/** What an invoice line's code is: a credit pack of a kind, another mapped kind, or not in the mapping at all. */
export function packOf(mapping: BillingSourceMapping, code: string): { kind: 'ai' | 'storage'; perUnit: number } | 'other' | 'unmapped' {
  const product = Object.hasOwn(mapping.products, code) ? mapping.products[code]! : undefined
  switch (product?.kind) {
    case undefined: return 'unmapped'
    case 'ai_pack': return { kind: 'ai', perUnit: product.units_per_unit }
    case 'storage_pack': return { kind: 'storage', perUnit: product.mb_per_unit }
    default: return 'other'
  }
}

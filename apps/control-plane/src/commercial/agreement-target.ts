import type { PoolClient } from 'pg'
import { addCadence, CommercialError, type AgreementTerms, type CatalogRelease, type ChargeTarget, type EntitlementSnapshot } from '@liwan/commercial-contracts'
import { compileEntitlements, DERIVED_LIMIT_KEYS, limitScopes } from '@liwan/commercial-contracts/server'
import type { AgreementRecord } from './agreement-records.js'
import { latestPublishedRelease } from './catalog-releases.js'
import { CommercialHttpError } from './lifecycle.js'

/** The contract's name for an application the release does not sell; the compiler calls it not selectable. */
export const asRefusal = (error: unknown): never => {
  if (!(error instanceof CommercialError)) throw error
  throw new CommercialHttpError(error.code === 'app_not_selectable' ? 'app_not_sellable' : error.code, 422, error.field)
}

/** What the applications and the capacity grant in a release. Every other platform limit is open. */
export function compileTerms(release: CatalogRelease, { apps, users, storage_mb, extra_branches }: AgreementTerms): EntitlementSnapshot {
  const limits = Object.fromEntries([...limitScopes(release, apps).platformKeys].filter(key => !DERIVED_LIMIT_KEYS.has(key)).map(key => [key, null]))
  try { return compileEntitlements({ release, apps, quantities: { users, storage_mb, extra_branches }, limits }) } catch (error) { return asRefusal(error) }
}

/** What the terms grant on the day they are delivered: the latest release, which every running subscription follows, so an older deal never takes a tenant back to an older one. */
export async function compileLatest(client: Pick<PoolClient, 'query'>, terms: AgreementTerms): Promise<EntitlementSnapshot> {
  const release = await latestPublishedRelease(client)
  if (!release) throw new CommercialHttpError('release_missing', 422, 'catalog_release_id')
  return compileTerms(release, terms)
}

/** What the order of an agreement delivers. */
export function targetOfAgreement({ id, version, terms }: AgreementRecord, entitlement: EntitlementSnapshot, period: { start: string; end: string }, term_start: string): ChargeTarget {
  const { apps, users, storage_mb, extra_branches, currency, exponent, recurring_minor, trial_days, cadence } = terms
  return {
    entitlement, apps, users, storage_mb, limits: {}, extra_branch_count: extra_branches, included_extra_branches: 0, currency, exponent, recurring_minor, extra_branches_minor: 0,
    trial_days, cadence, period_start: period.start, period_end: period.end, term_start, term_end: terms.end_date ?? addCadence(term_start, { unit: 'month', count: terms.term_months! }, 1),
    sold_as: { id, name: `Agreement ${version}` }, source: {},
  }
}

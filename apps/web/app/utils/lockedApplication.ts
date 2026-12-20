import { canReach, canReachPath, type AccessIdentity } from './accessPolicy'
import { activeManifests, manifestForPath } from '../modules/manifests'
import { hasFeature } from '../modules/registry'
import type { AppIcon, AppManifest } from '../modules/types'

/**
 * Why an application page is closed, as far as `/me` can tell. It cannot tell a trial that ended from an application the * agreement never held (both are `feature_not_included`), so it never claims either: `not_included` is worded for both.
 * `payment_suspended` needs `platform.state`, which the unpaid-invoice lock sets; any other read-only tenant is `read_only`.
 */
export type LockedCause = 'not_included' | 'payment_suspended' | 'read_only' | 'not_enabled'
/** `non_saas` has no subscription or payment, so manager and member get the same words. */
export type LockedAudience = 'manager' | 'member' | 'non_saas'

export interface LockedApplicationView {
  cause: LockedCause
  audience: LockedAudience
  /** The rail label key of the application the path belongs to, or null for a foundation path. */
  labelKey: string | null
  /** The application's id for a change request (`crm` for `crm.enabled`), or null for a foundation path. */
  appId: string | null
  /** A page of the application the user can still read, or null when the application is not readable. */
  dataPath: string | null
}

type LockedIdentity = NonNullable<AccessIdentity> & { commercial?: { mode?: string } }

export function lockedApplicationView(
  identity: LockedIdentity,
  path: string,
  code: 'feature_not_included' | 'tenant_read_only',
  canManage: boolean,
): LockedApplicationView {
  const nonSaas = identity.commercial?.mode === 'non_saas'
  const cause: LockedCause = nonSaas ? 'not_enabled'
    : code === 'feature_not_included' ? 'not_included'
      : identity.platform?.state === 'payment_suspended' ? 'payment_suspended' : 'read_only'
  const manifest = manifestForPath(path)
  const readable = !!manifest && (manifest.feature === null || identity.platform?.readable_features.includes(manifest.feature) === true)
  // The first landing the identity can really open, so "open existing data" never leads to another closed page.
  const landing = manifest && readable
    ? [...(manifest.landing ?? []).filter(entry => canReach(identity, entry.capability, entry.path) && canReachPath(identity, entry.path)).map(entry => entry.path), manifest.rail[0]?.to]
      .find((candidate): candidate is string => Boolean(candidate) && canReachPath(identity, candidate!))
    : undefined
  return {
    cause,
    audience: nonSaas ? 'non_saas' : canManage ? 'manager' : 'member',
    labelKey: manifest?.rail[0]?.labelKey ?? null,
    appId: manifest ? applicationId(manifest) : null,
    dataPath: landing ?? null,
  }
}

const ENABLED_FEATURE = /^([a-z][a-z0-9_]*)\.enabled$/
/** The id a change request names for an application: the prefix of its `<app>.enabled` feature, or null when it has none. */
export const applicationId = (manifest: AppManifest): string | null => ENABLED_FEATURE.exec(manifest.feature ?? '')?.[1] ?? null

export interface LockedApplicationEntry { appId: string; labelKey: string; icon: AppIcon }

/**
 * The applications the identity's subscription does not include, each with the id a change request names. Empty when no
 * feature gate is active (`non_saas`), so a company without commercial billing is never offered a request.
 */
export function lockedApplications(identity: AccessIdentity, manifests: readonly AppManifest[] = activeManifests()): LockedApplicationEntry[] {
  return manifests.flatMap((manifest) => {
    const appId = applicationId(manifest)
    const rail = manifest.rail[0]
    return appId && rail && !hasFeature(identity, manifest.feature) ? [{ appId, labelKey: rail.labelKey, icon: rail.icon }] : []
  })
}

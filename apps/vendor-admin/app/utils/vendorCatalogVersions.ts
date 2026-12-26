/** A catalog version as the control plane lists it: imported from the server, then validated, then published. */
export type CatalogVersionStatus = 'draft' | 'validated' | 'published'
export type CatalogVersionTier = {
  id: string
  name: string
  description?: string
  modules?: string[]
  features?: string[]
  feature_modules?: Record<string, { parent: string; requires?: string[] }>
  limits?: Record<string, number>
  sellable?: boolean
}
export type CatalogVersion = {
  id: string
  version: string
  status: CatalogVersionStatus
  created_at: string
  /** Recorded by the control plane when it has them; the console shows what exists and never invents it. */
  published_at?: string | null
  imported_by?: string | null
  published_by?: string | null
  solution: { base_modules?: string[], tiers?: CatalogVersionTier[] }
}

/** The version whose applications are the current offer: the newest published one, else the newest import (the list is newest first). */
export function currentCatalogVersion(versions: readonly CatalogVersion[]): CatalogVersion | null {
  return versions.find(version => version.status === 'published') ?? versions[0] ?? null
}

/** The versions a bundle release can be created from. */
export function publishedVersions(versions: readonly CatalogVersion[]): CatalogVersion[] {
  return versions.filter(version => version.status === 'published')
}

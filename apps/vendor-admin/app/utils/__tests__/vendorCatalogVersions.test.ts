import { describe, expect, it } from 'vitest'
import { publishedVersions, type CatalogVersion } from '../vendorCatalogVersions'

const version = (status: CatalogVersion['status'], tiers: NonNullable<CatalogVersion['solution']['tiers']> = []): CatalogVersion => ({ id: `c-${status}`, version: '2026.11', status, created_at: '2026-11-01T08:00:00Z', solution: { tiers } })

describe('publishedVersions', () => {
  it('keeps only published versions', () => {
    expect(publishedVersions([version('draft'), version('validated'), version('published')]).map(item => item.status)).toEqual(['published'])
  })
})

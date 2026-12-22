import { describe, expect, it } from 'vitest'
import { PLATFORM_READ_PAGE_SIZE } from '../platform/read/common.js'
import {
  CATALOG_VERSION_MAX, HOST_ID_PATTERN, HOST_RELEASE_STALE_AFTER_SECONDS, hostReleaseFileSchema, platformCatalogListSchema, platformCatalogVersionSchema, platformHostReleaseListSchema, platformHostReleaseSchema,
  platformPoolReleaseSchema,
} from '../platform/read/releases.js'

const id = '11111111-1111-4111-8111-111111111111'
const at = '2026-12-22T10:00:00.000Z'
const commit = 'a'.repeat(40)
const ref = 'refs/tags/release/19.0.1.0.6'
const catalog = {
  id, version: '1.0.0', status: 'published', created_at: at, published_at: at, imported_by: 'Staff Name', published_by: null,
  solution: { base_modules: ['core'], tiers: [{ id: 'crm', name: 'CRM', sellable: true }] },
}
const pool = { served: { commit, ref, at }, run: null, halted: { code: 'deploy_failed' }, grace: { commit, previous: commit, committedAt: at, expiresAt: at } }
const file = { contract: 1, host_id: 'host-1', observed_at: at, order: ['default'], pools: { default: pool } }
const host = { host_id: 'host-1', state: 'reported', observed_at: at, age_seconds: 10, stale: false, pools: [{ pool_id: 'default', ...pool }] }

describe('platform read contracts: releases catalog', () => {
  it('accepts a version and refuses an extra key, at any depth', () => {
    expect(platformCatalogVersionSchema.safeParse(catalog).success).toBe(true)
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, extra: 1 }).success).toBe(false)
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, solution: { ...catalog.solution, extra: 1 } }).success).toBe(false)
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, solution: { ...catalog.solution, tiers: [{ id: 'crm', name: 'CRM', sellable: true, description: 'x' }] } }).success).toBe(false)
  })
  it('accepts a version of the longest length the importer accepts, and no longer one', () => {
    expect(CATALOG_VERSION_MAX).toBe(100)
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, version: 'v'.repeat(100) }).success).toBe(true)
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, version: 'v'.repeat(101) }).success).toBe(false)
  })
  it('refuses a status outside the three and a tier id that is not technical', () => {
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, status: 'archived' }).success).toBe(false)
    expect(platformCatalogVersionSchema.safeParse({ ...catalog, solution: { base_modules: [], tiers: [{ id: 'Not Technical', name: 'x', sellable: true }] } }).success).toBe(false)
  })
  it('is a list of at most one page', () => {
    const valid = { items: [catalog], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE }
    expect(platformCatalogListSchema.safeParse(valid).success).toBe(true)
    expect(platformCatalogListSchema.safeParse({ ...valid, extra: 1 }).success).toBe(false)
  })
})

describe('platform read contracts: host release reports', () => {
  it('accepts the file a host writes and refuses an extra key at any depth', () => {
    expect(hostReleaseFileSchema.safeParse(file).success).toBe(true)
    expect(hostReleaseFileSchema.safeParse({ ...file, extra: 1 }).success).toBe(false)
    expect(hostReleaseFileSchema.safeParse({ ...file, pools: { default: { ...pool, extra: 1 } } }).success).toBe(false)
    expect(platformPoolReleaseSchema.safeParse({ ...pool, served: { commit, ref, at, version: [1, 0, 6] } }).success).toBe(false)
  })
  it('refuses a wrong contract version, a bad host id and an order that does not match the pools', () => {
    expect(hostReleaseFileSchema.safeParse({ ...file, contract: 2 }).success).toBe(false)
    for (const bad of ['', 'Host', '-a', 'a/b', 'a'.repeat(64)]) expect(hostReleaseFileSchema.safeParse({ ...file, host_id: bad }).success).toBe(false)
    expect(hostReleaseFileSchema.safeParse({ ...file, order: ['other'] }).success).toBe(false)
    expect(hostReleaseFileSchema.safeParse({ ...file, order: ['default', 'default'] }).success).toBe(false)
  })
  it('refuses the host ids that name a backup evidence file', () => {
    for (const reserved of ['drill', 'watch']) {
      expect(HOST_ID_PATTERN.test(reserved)).toBe(false)
      expect(hostReleaseFileSchema.safeParse({ ...file, host_id: reserved }).success).toBe(false)
    }
    for (const fine of ['drill-1', 'watch2', 'host-drill', 'host-1']) expect(HOST_ID_PATTERN.test(fine), fine).toBe(true)
  })
  it('refuses a commit, a ref, a phase and a code that are free text', () => {
    expect(platformPoolReleaseSchema.safeParse({ ...pool, served: { commit: 'short', ref, at } }).success).toBe(false)
    expect(platformPoolReleaseSchema.safeParse({ ...pool, served: { commit, ref: '/var/lib/x y', at } }).success).toBe(false)
    expect(platformPoolReleaseSchema.safeParse({ ...pool, run: { commit, ref, phase: 'Upgrading now', updatedAt: at } }).success).toBe(false)
    expect(platformPoolReleaseSchema.safeParse({ ...pool, halted: { code: 'Disk full at /srv' } }).success).toBe(false)
  })
  it('accepts an answer item and refuses an extra key', () => {
    expect(platformHostReleaseSchema.safeParse(host).success).toBe(true)
    expect(platformHostReleaseSchema.safeParse({ ...host, extra: 1 }).success).toBe(false)
    expect(platformHostReleaseSchema.safeParse({ host_id: 'host-2', state: 'unreadable', observed_at: null, age_seconds: null, stale: true, pools: [] }).success).toBe(true)
  })
  it('carries the stale threshold and an optional reason, and refuses another threshold', () => {
    const valid = { items: [host], total: 1, page: 1, page_size: PLATFORM_READ_PAGE_SIZE, stale_after_seconds: HOST_RELEASE_STALE_AFTER_SECONDS, truncated: false }
    expect(HOST_RELEASE_STALE_AFTER_SECONDS).toBe(1800)
    expect(platformHostReleaseListSchema.safeParse(valid).success).toBe(true)
    expect(platformHostReleaseListSchema.safeParse({ ...valid, items: [], total: 0, note: 'no_host_reports' }).success).toBe(true)
    expect(platformHostReleaseListSchema.safeParse({ ...valid, note: 'other' }).success).toBe(false)
    expect(platformHostReleaseListSchema.safeParse({ ...valid, stale_after_seconds: 60 }).success).toBe(false)
    expect(platformHostReleaseListSchema.safeParse({ ...valid, extra: 1 }).success).toBe(false)
    expect(platformHostReleaseListSchema.safeParse({ ...valid, truncated: true }).success).toBe(true)
    expect(platformHostReleaseListSchema.safeParse({ ...valid, truncated: undefined }).success).toBe(false)
  })
})

import { describe, expect, it } from 'vitest'
import { createHash } from 'node:crypto'
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { KNOWN_SOURCES, readKnownSource, requirePublishableSource, resolveCatalogSource } from './catalog-source.js'

const repo = join(import.meta.dirname, '../../../..')
const sha = (name: string) => createHash('sha256').update(readFileSync(join(repo, 'deploy/catalog/solutions', name))).digest('hex')

describe('catalog source resolution by sha256', () => {
  it('resolves the current catalog sha to platform_v5.json', async () => {
    expect((await resolveCatalogSource(repo, sha('platform_v5.json'))).name).toBe('platform_v5.json')
  })
  it('publishes the v5 catalog and only that one', async () => {
    expect((await readKnownSource(repo, 'platform_v5.json')).name).toBe('platform_v5.json')
    expect((await readKnownSource(repo)).name).toBe('platform_v5.json')
  })

  it('lets a stored entry move towards publication only from the publishable catalog', async () => {
    expect((await requirePublishableSource(repo, sha('platform_v5.json'))).name).toBe('platform_v5.json')
    await expect(requirePublishableSource(repo, '0'.repeat(64))).rejects.toThrow('catalog_source_unavailable')
  })

  it('rejects zero matches', async () => {
    await expect(resolveCatalogSource(repo, '0'.repeat(64))).rejects.toThrow('catalog_source_unavailable')
  })
  it('rejects byte-identical duplicates as ambiguous', async () => {
    const dir = mkdtempSync(join(tmpdir(), 'catsrc-'))
    mkdirSync(join(dir, 'deploy/catalog/solutions'), { recursive: true })
    copyFileSync(join(repo, 'deploy/catalog/solutions/platform_v5.json'), join(dir, 'deploy/catalog/solutions/platform_v5.json'))
    copyFileSync(join(repo, 'deploy/catalog/solutions/platform_v5.json'), join(dir, 'deploy/catalog/solutions/duplicate.json'))
    // Simulate a second registered catalog whose bytes are identical: the registry is deliberately extensible, so the
    // ambiguity guard must still hold for the day one is added.
    const registry = KNOWN_SOURCES as unknown as string[]
    registry.push('duplicate.json')
    try {
      await expect(resolveCatalogSource(dir, sha('platform_v5.json'))).rejects.toThrow('catalog_source_ambiguous')
    } finally {
      registry.pop()
    }
  })
  it('readKnownSource only accepts the current catalog, by name', async () => {
    await expect(readKnownSource(repo, 'legacy.json')).rejects.toThrow('catalog_source_not_publishable')
    await expect(readKnownSource(repo, '../../../etc/passwd')).rejects.toThrow('catalog_source_unavailable')
    await expect(readKnownSource(repo, 'other.json')).rejects.toThrow('catalog_source_not_publishable')
    await expect(readKnownSource(repo, 'deploy/catalog/solutions/platform_v5.json')).resolves.toMatchObject({ name: 'platform_v5.json' })
  })
})

import { PROVISION_ERROR_CODES } from './job-quarantine.js'
describe('provision error_code allowlist', () => {
  it('pins every allowlisted non-secret code and excludes opaque ones', () => {
    for (const code of ['policy_script_failed', 'target_mismatch', 'policy_already_initialized', 'features_mismatch', 'modules_mismatch', 'profile_invalid', 'classification_conflict', 'snapshot_invalid', 'catalog_source_unavailable', 'catalog_source_ambiguous', 'runtime_writer_present', 'runtime_writer_after_effect', 'backup_key_unavailable']) expect(PROVISION_ERROR_CODES.has(code)).toBe(true)
    for (const code of ['shared_effect_unverified', 'Traceback (most recent call last)', 'runtime_path_invalid', 'odoo_restart_failed', 'inventory_too_large']) expect(PROVISION_ERROR_CODES.has(code)).toBe(false)
  })
})

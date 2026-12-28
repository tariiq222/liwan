import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { PROVISION_ERROR_CODES, QUARANTINE_CODES, quarantineCode } from './job-quarantine.js'

const lifecycle = join(import.meta.dirname, '../../../../tools/shared_saas_lifecycle')
const source = (name: string) => readFileSync(join(lifecycle, name), 'utf8')
const words = (text: string) => [...text.matchAll(/'([a-z][a-z0-9_]+)'/g)].map(match => match[1]!)

describe('quarantine codes', () => {
  it('knows every code the subscription effect can answer', () => {
    const effect = source('subscription_effect.py')
    const codes = [...effect.matchAll(/(?:EffectError\(|_uuid\([^,]+, )'([a-z_]+)'/g)].map(match => match[1]!)
    const scripted = words(/SCRIPT_ERRORS = frozenset\(\{([^}]+)\}\)/.exec(effect)![1]!)
    expect(codes).toContain('restore_target_unverified')
    expect([...codes, ...scripted].filter(code => !QUARANTINE_CODES.has(code))).toEqual([])
  })

  it('knows every refusal the backup and restore effects report by name', () => {
    const effect = source('odoo_effect.py')
    const reported = ['WRITER_REFUSALS', 'STREAM_REFUSALS', 'BACKUP_REFUSALS', 'LIMIT_REFUSALS'].flatMap(name => words(new RegExp(`^${name} = (.+)$`, 'm').exec(effect)![1]!))
    expect(reported).toEqual(expect.arrayContaining(['archive_limit','storage_insufficient','artifact_stalled','backup_format_retired']))
    expect(reported.filter(code => !PROVISION_ERROR_CODES.has(code))).toEqual([])
  })

  it.each(['applied_order_missing', 'commercial_lifecycle_authority_unavailable'])('preserves the restore refusal %s for quarantine', code => {
    expect(quarantineCode(Error(code))).toBe(code)
  })

  it('passes on a known code and never other text', () => {
    expect(quarantineCode(Error('restore_target_unverified'))).toBe('restore_target_unverified')
    for (const other of [Error('Traceback: /srv/liwan/secret'), Error('looks_like_a_code'), undefined, null, {}]) expect(quarantineCode(other)).toBe('unrecognized_error')
  })
})

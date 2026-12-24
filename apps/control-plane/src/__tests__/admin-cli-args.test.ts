import { describe, expect, it } from 'vitest'
import { operatorName, parseArgs, reason, uuid } from '../admin-cli/args.js'

const id = '0b6f3f3e-5f0e-4a43-9f43-6d1f0b5a7c11'

describe('admin CLI argument helpers', () => {
  it('trims the reason and keeps the 3-1000 character rule', () => {
    expect(reason('  needs a pause  ')).toBe('needs a pause')
    // An emoji is one character here, as it is in the database, though JavaScript counts two.
    for (const good of ['\u{1F600}ab', '\u{1F600}'.repeat(1000)]) expect(reason(good)).toBe(good)
    for (const bad of [undefined, '', '  ab  ', 'x'.repeat(1001), '\u{1F600}a', '\u{1F600}'.repeat(1001)]) expect(() => reason(bad)).toThrow('reason of 3-1000 characters required')
  })
  it('accepts a lower-case UUID only', () => {
    expect(uuid(id)).toBe(id)
    for (const bad of [undefined, '', 'tenant', id.toUpperCase(), `${id}0`]) expect(() => uuid(bad)).toThrow('UUID required')
  })
  it('names the operator from the required flag, and refuses a missing, reserved or malformed name', () => {
    expect(operatorName('alice')).toBe('cli:alice')
    expect(operatorName('a.b_c@d-1')).toBe('cli:a.b_c@d-1')
    expect(() => operatorName(undefined)).toThrow('--operator <name> required')
    for (const bad of ['operator', 'System', '', 'has space', 'x'.repeat(65), 'semi;colon']) expect(() => operatorName(bad)).toThrow()
  })

  describe('parseArgs', () => {
    const spec = { positional: ['tenant-id'], options: ['note'] } as const
    it('reads positionals, the common flags and the command flags in any order', () => {
      const parsed = parseArgs(['--reason', ' pause it ', id, '--operator', 'alice', '--note', 'n1', '--dry-run'], spec)
      expect(parsed).toEqual({ positional: [id], reason: 'pause it', operator: 'cli:alice', dryRun: true, options: { note: 'n1' }, switches: new Set() })
    })
    it('keeps dry-run off unless asked and the command flags empty', () => {
      const parsed = parseArgs([id, '--reason', 'pause it', '--operator', 'alice'], spec)
      expect(parsed.dryRun).toBe(false)
      expect(parsed.options).toEqual({})
    })
    it('refuses a missing operator, with no host-user default', () => {
      expect(() => parseArgs([id, '--reason', 'pause it'], spec)).toThrow('--operator <name> required')
    })
    it('refuses a missing or short reason', () => {
      expect(() => parseArgs([id], spec)).toThrow('reason of 3-1000 characters required')
      expect(() => parseArgs([id, '--reason', 'no'], spec)).toThrow('reason of 3-1000 characters required')
    })
    it('refuses a reserved operator', () => {
      expect(() => parseArgs([id, '--reason', 'pause it', '--operator', 'operator'], spec)).toThrow('reserved')
    })
    it('refuses unknown, repeated and valueless flags', () => {
      expect(() => parseArgs([id, '--reason', 'pause it', '--operator', 'alice', '--force'], spec)).toThrow('unknown flag --force')
      expect(() => parseArgs([id, '--reason', 'pause it', '--reason', 'again', '--operator', 'alice'], spec)).toThrow('--reason given twice')
      expect(() => parseArgs([id, '--reason', 'pause it', '--operator', 'alice', '--dry-run', '--dry-run'], spec)).toThrow('--dry-run given twice')
      expect(() => parseArgs([id, '--reason'], spec)).toThrow('--reason requires a value')
      expect(() => parseArgs([id, '--reason', '--dry-run'], spec)).toThrow('--reason requires a value')
    })
    it('reads the switches a command declares, without a value, and refuses one given twice or not declared', () => {
      const switched = { positional: ['tenant-id'], switches: ['on', 'off'] } as const
      const parsed = parseArgs(['--on', id, '--reason', 'pause it', '--dry-run', '--operator', 'alice'], switched)
      expect(parsed).toEqual({ positional: [id], reason: 'pause it', operator: 'cli:alice', dryRun: true, options: {}, switches: new Set(['on']) })
      expect(() => parseArgs([id, '--on', '--on', '--reason', 'pause it', '--operator', 'alice'], switched)).toThrow('--on given twice')
      expect(() => parseArgs([id, '--on', '--reason', 'pause it', '--operator', 'alice'], spec)).toThrow('unknown flag --on')
      expect(() => parseArgs([id, '--reason', '--on', '--operator', 'alice'], switched)).toThrow('--reason requires a value')
    })
    it('refuses a missing or extra positional', () => {
      expect(() => parseArgs(['--reason', 'pause it', '--operator', 'alice'], spec)).toThrow('expected 1 argument(s)')
      expect(() => parseArgs([id, id, '--reason', 'pause it', '--operator', 'alice'], spec)).toThrow('expected 1 argument(s)')
    })
  })
})

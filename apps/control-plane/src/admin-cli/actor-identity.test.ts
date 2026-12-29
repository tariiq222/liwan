import { describe, expect, it } from 'vitest'
import { parseActorArgs } from './platform-actor-args.js'

const subject = '32f825f9-32b1-4cff-bd97-45c6e9ef5e32'
const flags = ['42', '--issuer', 'verified-instance', '--subject', subject, '--capability', 'audit.read', '--operator', 'owner', '--reason', 'Match verified staff account']
describe('platform actor CLI identity', () => {
  it('requires a permanent subject and the configured trusted issuer alongside named operator and numeric metadata', () => {
    expect(parseActorArgs(flags, 'verified-instance')).toMatchObject({ userId: 42, issuer: 'verified-instance', subject, operator: 'cli:owner' })
    expect(() => parseActorArgs(flags, 'another-instance')).toThrow('trusted')
    expect(() => parseActorArgs(flags, undefined)).toThrow('configured')
    expect(() => parseActorArgs(flags.filter(value => value !== '--subject' && value !== subject), 'verified-instance')).toThrow('subject')
    expect(() => parseActorArgs(flags.map(value => value === subject ? subject.toUpperCase() : value), 'verified-instance')).toThrow('subject')
  })
})

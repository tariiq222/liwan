import { describe, expect, it } from 'vitest'
import { parseActorArgs } from '../../admin-cli/platform-actor-args.js'

const subject = 'a9e00877-ec70-45ec-a031-e667fbd97394'
const args = ['7', '--issuer', 'liwan-instance', '--subject', subject, '--capability', 'workspaces.support.enter', '--operator', 'owner', '--reason', 'Assigned support visit']

describe('explicit platform support capability', () => {
  it('lets the operator grant the named capability to one permanent staff identity', () => {
    expect(parseActorArgs(args, 'liwan-instance')).toMatchObject({
      issuer: 'liwan-instance', subject, userId: 7, capability: 'workspaces.support.enter',
      operator: 'cli:owner', reason: 'Assigned support visit',
    })
  })

  it('still requires the trusted issuer, staff subject and operator reason', () => {
    expect(() => parseActorArgs(args, 'another-instance')).toThrow()
    for (const flag of ['--subject', '--reason']) {
      const missing = [...args]
      missing.splice(missing.indexOf(flag), 2)
      expect(() => parseActorArgs(missing, 'liwan-instance')).toThrow()
    }
  })
})

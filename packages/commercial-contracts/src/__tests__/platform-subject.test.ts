import { randomBytes } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import { platformRequestEnvelopeSchema } from '../platform/index'
import { signPlatformRequest, verifyPlatformRequest } from '../platform/server'
import { signServiceRequest } from '../server'

const subject = 'a9e00877-ec70-45ec-a031-e667fbd97394'
const key = randomBytes(48).toString('hex')
const issuer = 'liwan-subject-fixture'
const path = '/v1/platform/audit'

describe('platform permanent subject', () => {
  it('requires a canonical permanent subject while retaining signed numeric display metadata', () => {
    const envelope = { actor_subject: subject, actor_user_id: 42, input: {} }
    expect(platformRequestEnvelopeSchema.safeParse(envelope).success).toBe(true)
    for (const actor_subject of [undefined, '42', subject.toUpperCase(), '', null, '00000000-0000-0000-0000-000000000000']) {
      expect(platformRequestEnvelopeSchema.safeParse({ ...envelope, actor_subject }).success).toBe(false)
    }
    expect(platformRequestEnvelopeSchema.safeParse({ actor_user_id: 42, input: {} }).success).toBe(false)
  })

  it('verifies the signed subject without changing the existing numeric service actor', () => {
    const envelope = { actor_subject: subject, actor_user_id: 42, input: {} }
    const signed = signPlatformRequest({ method: 'POST', path, envelope, issuer, key })
    expect(signed.headers['x-liwan-actor']).toBe('42')
    expect(verifyPlatformRequest({ method: 'POST', path, raw: signed.body, headers: signed.headers, issuer, key })?.envelope).toEqual(envelope)
    const missing = JSON.stringify({ actor_user_id: 42, input: {} })
    expect(verifyPlatformRequest({ method: 'POST', path, raw: missing, headers: signServiceRequest({ method: 'POST', path, body: missing, actor: 42, issuer, key }), issuer, key })).toBeNull()
  })
})

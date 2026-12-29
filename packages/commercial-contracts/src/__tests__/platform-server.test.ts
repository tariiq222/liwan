const subject = 'a9e00877-ec70-45ec-a031-e667fbd97394'
import { randomBytes } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import { signServiceRequest } from '../server'
import { signPlatformRequest, verifyPlatformRequest } from '../platform/server'

const key = randomBytes(32).toString('hex')
const issuer = 'liwan-instance'
const path = '/v1/platform/workspaces/6f1c3d8e-0000-4000-8000-000000000002/deletion/withdraw'
const envelope = { actor_user_id: 42, actor_subject: subject, input: { reason: 'Customer asked' } }
const sign = (extra: Partial<Parameters<typeof signPlatformRequest>[0]> = {}) => signPlatformRequest({ method: 'POST', path, envelope, issuer, key, ...extra })
const verify = (signed: { headers: Record<string, string>; body: string }, extra: Partial<Parameters<typeof verifyPlatformRequest>[0]> = {}) =>
  verifyPlatformRequest({ method: 'POST', path, raw: signed.body, headers: signed.headers, issuer, key, ...extra })

describe('platform request signing', () => {
  it('verifies what it signed and returns the envelope with the signed nonce and time', () => {
    const signed = sign({ timestamp: 1_800_000_000, nonce: 'nonce-1' })
    expect(verify(signed, { now: 1_800_000_000 })).toEqual({ envelope, nonce: 'nonce-1', timestamp: 1_800_000_000, issuer })
    expect(signed.headers['x-liwan-actor']).toBe('42')
  })

  it('refuses a changed body, key, issuer, method or path', () => {
    const signed = sign()
    expect(verify({ ...signed, body: JSON.stringify({ ...envelope, input: { reason: 'Other reason' } }) })).toBeNull()
    expect(verify(signed, { key: randomBytes(32).toString('hex') })).toBeNull()
    expect(verify(signed, { issuer: 'other-instance' })).toBeNull()
    expect(verify(signed, { method: 'GET' })).toBeNull()
    expect(verify(signed, { path: `${path}x` })).toBeNull()
  })

  it('refuses a signature older or newer than 30 seconds', () => {
    const now = Math.floor(Date.now() / 1000)
    expect(verify(sign({ timestamp: now - 31 }), { now })).toBeNull()
    expect(verify(sign({ timestamp: now + 31 }), { now })).toBeNull()
    expect(verify(sign({ timestamp: now - 30 }), { now })).not.toBeNull()
  })

  it('refuses an actor header that differs from the actor in the body', () => {
    const body = JSON.stringify(envelope)
    const other = signServiceRequest({ method: 'POST', path, body, actor: 43, issuer, key })
    expect(verify({ headers: other, body })).toBeNull()
  })

  it('refuses a body that is not an envelope, even when it is signed', () => {
    for (const body of ['not json', '[]', JSON.stringify({ actor_user_id: 42 }), JSON.stringify({ ...envelope, extra: true })]) {
      expect(verify({ headers: signServiceRequest({ method: 'POST', path, body, actor: 42, issuer, key }), body })).toBeNull()
    }
  })

  it('answers null, never an error, to hostile headers', () => {
    const signed = sign()
    expect(verify({ ...signed, headers: {} })).toBeNull()
    expect(verify({ ...signed, headers: { ...signed.headers, 'x-liwan-signature': ['a', 'b'] as never } })).toBeNull()
    expect(verify({ ...signed, headers: { ...signed.headers, 'x-liwan-signature': 'zz' } })).toBeNull()
    expect(verify(signed, { key: 'short' })).toBeNull()
  })

  it('sends the body it signed', () => {
    expect(sign().body).toBe(JSON.stringify(envelope))
  })
})

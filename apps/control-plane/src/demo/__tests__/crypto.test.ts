import { createHmac, hkdfSync } from 'node:crypto'
import { describe, expect, it } from 'vitest'
import { addressKey, codeDigest, demoKeys, emailKey, enterTokenHash, exactEmailKey, newCode, openCredentials, openEnterToken, sealCredentials, sealEnterToken, statusDigest } from '../crypto.js'

const SECRET = 'synthetic-demo-secret-'.repeat(3)
const keys = demoKeys(SECRET)
const credentials = { login: 'visitor@mail.example.test', password: 'synthetic-password', deviceToken: 'synthetic-device' }

describe('demo crypto', () => {
  it('derives a different key for every purpose and secret', () => {
    const all = [keys, demoKeys(`${SECRET}x`)].flatMap(ring => [ring.email, ring.address, ring.code, ring.status, ...ring.box.secrets.values()])
    expect(new Set(all.map(key => key.toString('hex'))).size).toBe(10)
    expect(keys.email).toEqual(Buffer.from(hkdfSync('sha256', SECRET, '', 'liwan-demo:email', 32)))
    expect(addressKey(keys, 'same')).not.toEqual(statusDigest(keys, 'same'))
  })

  it('names an exact address by the HMAC of its lowercase form, tag included', () => {
    expect(exactEmailKey(keys, 'Visitor+Demo@MAIL.example.test')).toEqual(createHmac('sha256', keys.email).update('visitor+demo@mail.example.test').digest())
    expect(exactEmailKey(keys, 'visitor+demo@mail.example.test')).not.toEqual(exactEmailKey(keys, 'visitor@mail.example.test'))
  })

  it('names a person by the HMAC of the lowercase address without the tag', () => {
    const expected = createHmac('sha256', keys.email).update('visitor@mail.example.test').digest()
    for (const address of ['visitor@mail.example.test', 'Visitor@MAIL.example.test', 'visitor+demo@mail.example.test', 'visitor+a+b@mail.example.test']) expect(emailKey(keys, address)).toEqual(expected)
    for (const address of ['visitor2@mail.example.test', 'visitor@mail2.example.test', '+visitor@mail.example.test', '+tag@mail.example.test']) expect(emailKey(keys, address)).not.toEqual(expected)
    expect(emailKey(keys, '+one@mail.example.test')).not.toEqual(emailKey(keys, '+two@mail.example.test'))
  })

  it('makes six-digit codes and binds a digest to its address', () => {
    for (let draw = 0; draw < 200; draw++) expect(newCode()).toMatch(/^[0-9]{6}$/)
    const [one, two] = [exactEmailKey(keys, 'one@mail.example.test'), exactEmailKey(keys, 'two@mail.example.test')]
    expect(codeDigest(keys, one, '123456')).toEqual(codeDigest(keys, one, '123456'))
    expect(codeDigest(keys, one, '123456')).not.toEqual(codeDigest(keys, two, '123456'))
  })

  it('opens a box only for its own handoff, its own part and under its own secret', () => {
    const box = sealCredentials(keys, 'handoff-1', credentials)
    expect(box.toString('latin1')).not.toContain(credentials.password)
    expect(openCredentials(keys, 'handoff-1', box)).toEqual(credentials)
    expect(() => openCredentials(keys, 'handoff-2', box)).toThrow()
    expect(() => openEnterToken(keys, 'handoff-1', box)).toThrow()
    expect(() => openCredentials(demoKeys(`${SECRET}x`), 'handoff-1', box)).toThrow()
    expect(openEnterToken(keys, 'handoff-1', sealEnterToken(keys, 'handoff-1', 'token'))).toBe('token')
    expect(enterTokenHash('token')).toHaveLength(32)
  })
})

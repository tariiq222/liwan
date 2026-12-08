import { randomUUID } from 'node:crypto'
import type { Pool, PoolClient } from 'pg'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { boxKeyId, open } from '../admin-auth/crypto.js'
import { enqueueTokenDeletion, processTokenDeletions, TOKEN_DELETE_UNMATCHED_ACTION, TOKEN_DELETE_UNMATCHED_REASON } from '../commercial/payment-token-deletion.js'
import type { PaymentAdapter } from '../commercial/payment-adapter.js'
import { decodeTokenDeletionBox, openTokenDeletion, paymentTokenAad, PaymentTokenUnreadable, sealTokenDeletion } from '../commercial/payment-token.js'
import type { Keyring } from '../shared/keyring.js'
import { testKeyring } from './helpers/keyring.js'

describe('payment token deletion box', () => {
  const id = randomUUID()
  const ring = testKeyring(17, 'test-k1')
  const token = 'synthetic-provider-token'

  it('encodes a payment-ring box bound to one outbox row, not a payment method', () => {
    const boxed = sealTokenDeletion(ring, id, token)
    expect(JSON.stringify(boxed)).not.toContain(token)
    const bytes = decodeTokenDeletionBox(boxed)!
    expect(boxKeyId(bytes)).toBe(ring.currentId)
    expect(openTokenDeletion(id, boxed, ring)).toBe(token)
    expect(() => openTokenDeletion(randomUUID(), boxed, ring)).toThrow(PaymentTokenUnreadable)
    expect(() => open(ring, bytes, paymentTokenAad(id))).toThrow()
  })

  it('enqueues only a sealed token, using the actual insert id and leaving metadata readable', async () => {
    const secret = Buffer.alloc(32, 21).toString('hex')
    vi.stubEnv('PAYMENT_TOKEN_KEYS', `${ring.currentId}:${secret}`)
    vi.stubEnv('PAYMENT_TOKEN_KEY_ID', ring.currentId)
    const query = vi.fn(async (_sql: string, _params: unknown[]) => ({ rowCount: 1 }))
    const source = { provider: 'moyasar', mode: 'test' }
    const owner = { customer_id: randomUUID(), payment_method_id: randomUUID(), card: { brand: 'visa', last_four: '4242' } }
    try {
      await enqueueTokenDeletion({ query } as unknown as PoolClient, source, token, owner.payment_method_id, 'removed', owner)
      expect(query).toHaveBeenCalledOnce()
      const [, params] = query.mock.calls[0]
      const [rowId, , , , raw] = params as [string, string, string, string, string]
      expect(raw).not.toContain(token)
      const payload = JSON.parse(raw)
      expect(payload).toEqual({ ...source, ...owner, token: { box: expect.any(String) } })
      expect(openTokenDeletion(rowId, payload.token)).toBe(token)
    } finally { vi.unstubAllEnvs() }
  })

  it('distinguishes a missing key from a known key that cannot authenticate the box', () => {
    const boxed = sealTokenDeletion(ring, id, token)
    expect(() => openTokenDeletion(id, boxed, testKeyring(18, 'test-k2'))).toThrow(expect.objectContaining({ code: 'payment_token_key_unavailable', keyId: ring.currentId }))
    expect(() => openTokenDeletion(id, boxed, testKeyring(18, ring.currentId))).toThrow(PaymentTokenUnreadable)
    expect(() => openTokenDeletion(id, token, ring)).toThrow(PaymentTokenUnreadable)
  })

  const boxed = sealTokenDeletion(ring, id, token)
  const bytes = Buffer.from(boxed.box, 'base64')
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/'
  // 59 bytes end in `x=`: the decoder ignores the four spare bits of `x`, so the next character spells the same bytes.
  const padded = sealTokenDeletion(ring, id, 'synthetic-provider-toke')
  const respelled = `${padded.box.slice(0, -2)}${alphabet[alphabet.indexOf(padded.box.at(-2)!) + 1]}=`

  it('preserves exactly the envelope a job was sealed with', () => {
    expect(decodeTokenDeletionBox(boxed)).toEqual(bytes)
    expect(decodeTokenDeletionBox(padded)).toEqual(Buffer.from(padded.box, 'base64'))
  })

  it.each([
    ['a one-byte envelope', { box: '00' }],
    ['an envelope too short for an iv, a tag and a body', { box: 'AAAA' }],
    ['an id outside the key id grammar', { box: Buffer.concat([Buffer.from([1]), Buffer.from('A'), Buffer.alloc(28), Buffer.from('x')]).toString('base64') }],
    ['the same bytes in a base64 spelling that is not canonical', { box: respelled }],
    ['an envelope with no body', { box: bytes.subarray(0, bytes.length - token.length).toString('base64') }],
    ['a wrapper with a second key', { ...boxed, v: 2 }],
    ['a wrapper whose box is not text', { box: 7 }],
    ['a wrapper with no box', {}],
    ['nothing', null],
  ])('refuses %s, so the migration seals or rejects the row instead of preserving it', (_case, value) => {
    expect(decodeTokenDeletionBox(value)).toBeNull()
    let failure: unknown
    try { openTokenDeletion(id, value, ring) } catch (error) { failure = error }
    expect(failure).toBeInstanceOf(PaymentTokenUnreadable)
    expect((failure as PaymentTokenUnreadable).keyId).toBeNull()
  })
})

describe('the token deletion worker', () => {
  // The environment spells a secret as its own bytes, so the process ring and this ring are the same key.
  const secret = 'synthetic-payment-token-ring-secret'
  const ring: Keyring = { currentId: 'test-k1', secrets: new Map([['test-k1', Buffer.from(secret)]]) }
  const lease = '2026-01-01 00:05:00.000000+00'
  type Candidate = { id: string; created_at_cursor: string; created_at: Date; attempts: number; token: unknown; payment_method_id: string | null }
  /** A due job of the fixture adapter, its token sealed for its own row id. */
  const job = (over: Partial<Candidate> = {}): Candidate => {
    const id = randomUUID()
    return { id, created_at_cursor: '2026-01-01 00:00:00.000000+00', created_at: new Date(), attempts: 0, payment_method_id: null,
      token: sealTokenDeletion(ring, id, 'synthetic-card-token'), ...over }
  }
  const gone = () => { const id = randomUUID(); return job({ token: sealTokenDeletion(testKeyring(18, 'test-k2'), id, 'synthetic-card-token') }) }
  const malformed = job({ token: { box: 'AAAA' } })
  const card = randomUUID()
  /** An unauthentic box under a configured key: the last byte of the body is flipped, so the tag cannot match. */
  const unauthentic = job({ payment_method_id: card })
  const flipped = Buffer.from((unauthentic.token as { box: string }).box, 'base64')
  flipped[flipped.length - 1] ^= 1

  type Statement = { sql: string; params: unknown[] }
  /** A scripted database: the rows each SELECT answers with, and every statement the worker sends. */
  function database(script: { unmatched?: unknown[]; pages?: unknown[][] } = {}) {
    const statements: Statement[] = []
    const client = {
      query: vi.fn(async (sql: string, params: unknown[] = []) => {
        statements.push({ sql, params })
        const first = sql.trimStart()
        if (sql.includes("ob.payload ? 'token' AS has_token")) return { rows: script.unmatched ?? [] }
        if (sql.includes("payload->'token' AS token")) return { rows: script.pages?.shift() ?? [] }
        if (first.startsWith("UPDATE commercial_outbox SET next_attempt_at = now() + interval '5 minutes'")) return { rows: [{ lease_until: lease }] }
        if (first.startsWith('UPDATE commercial_outbox SET status=CASE')) return { rowCount: 1 }
        return { rows: [], rowCount: 0 }
      }),
      release: vi.fn(),
    }
    const writes = () => statements.filter(statement => /^(INSERT|UPDATE|DELETE)/.test(statement.sql.trimStart()))
    const claims = () => statements.filter(({ sql }) => sql.includes("payload->'token' AS token")).length
    return { pool: { connect: async () => client, query: vi.fn() } as unknown as Pool, writes, claims }
  }
  /** Each write as the table it changes and its parameters. */
  const changes = (db: ReturnType<typeof database>) => db.writes().map(({ sql, params }) => [sql.trimStart().split(' ').slice(0, 3).join(' '), params])
  const adapterWith = (deleteToken: PaymentAdapter['deleteToken']) => ({ provider: 'simulator', mode: 'simulator', deleteToken }) as unknown as PaymentAdapter

  beforeEach(() => {
    vi.stubEnv('PAYMENT_TOKEN_KEYS', `test-k1:${secret}`)
    vi.stubEnv('PAYMENT_TOKEN_KEY_ID', 'test-k1')
  })
  afterEach(() => { vi.unstubAllEnvs(); vi.restoreAllMocks() })

  it('reports a job no adapter here can deliver, and leaves the job, its box and the card untouched', async () => {
    const unmatched = { id: randomUUID(), customer_id: randomUUID(), provider: 'moyasar', has_token: true }
    const db = database({ unmatched: [unmatched] })
    expect(await processTokenDeletions(db.pool, undefined)).toBe(0)
    const [audit] = db.writes()
    expect(db.writes()).toHaveLength(1)
    expect(audit!.sql.trimStart().startsWith('INSERT INTO audit_events')).toBe(true)
    const [, action, subject, reason, metadata] = audit!.params
    expect({ action, subject, reason, metadata: JSON.parse(metadata as string) }).toEqual({
      action: TOKEN_DELETE_UNMATCHED_ACTION, subject: unmatched.id, reason: TOKEN_DELETE_UNMATCHED_REASON,
      metadata: { outbox_id: unmatched.id, customer_id: unmatched.customer_id, provider: 'moyasar' } })
  })

  it('fails a job that carries no token with token_absent, wherever it is found, and touches no card', async () => {
    const absent = { id: randomUUID(), customer_id: randomUUID(), provider: 'unknown', has_token: false }
    const scanned = database({ unmatched: [absent] })
    await processTokenDeletions(scanned.pool, undefined)
    expect(changes(scanned)).toEqual([['UPDATE commercial_outbox SET', [absent.id, 'token_absent', null]]])
    // The settlement path skips the scan, so the claim finds it instead; its job still names a removed card.
    const pending = job({ token: null, payment_method_id: card })
    const claimed = database({ pages: [[pending]] })
    const deleteToken = vi.fn()
    await processTokenDeletions(claimed.pool, adapterWith(deleteToken), { settlement: true })
    expect(deleteToken).not.toHaveBeenCalled()
    expect(changes(claimed)).toEqual([['UPDATE commercial_outbox SET', [pending.id, 'token_absent', null]]])
  })

  it('fails a box that cannot authenticate under a configured key, strips it and clears the removed card', async () => {
    const db = database({ pages: [[{ ...unauthentic, token: { box: flipped.toString('base64') } }]] })
    const deleteToken = vi.fn()
    await processTokenDeletions(db.pool, adapterWith(deleteToken))
    expect(deleteToken).not.toHaveBeenCalled()
    expect(changes(db)).toEqual([
      ['UPDATE commercial_outbox SET', [unauthentic.id, 'payment_token_unreadable', null]],
      ['UPDATE payment_methods SET', [card]],
    ])
  })

  it.each([
    ['timeout', 'timeout'], ['not_found', 'not_found'], ['validation_error', 'validation_error'],
    ['sim_secret_9f', 'provider_error'], ['ECONNRESET', 'provider_error'], [undefined, 'provider_error'],
  ])('keeps the row and the log to %s as %s', async (reported, expected) => {
    const pending = job()
    const db = database({ pages: [[pending]] })
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    const error = new Error('boom')
    if (reported !== undefined) Object.assign(error, { code: reported })
    await processTokenDeletions(db.pool, adapterWith(vi.fn().mockRejectedValue(error)))
    // Not old and within its tries: the job stays pending under its lease, with the validated code only.
    expect(changes(db)).toEqual([
      ['UPDATE commercial_outbox SET', [pending.id]], // the five minute lease
      ['UPDATE commercial_outbox SET', [pending.id, expected, lease]],
    ])
    expect(db.writes()[1]!.sql).toContain('UPDATE commercial_outbox SET attempts = attempts + 1')
    expect(log).toHaveBeenCalledOnce()
    expect(JSON.parse(log.mock.calls[0]![0] as string)).toEqual({ event: 'payment_token_delete_failed', outbox_id: pending.id, code: expected })
  })

  it('scans one page after a settlement and stays quiet about what it cannot open', async () => {
    const db = database({ pages: [[gone(), gone(), gone()], [gone()], [gone()]] })
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(await processTokenDeletions(db.pool, adapterWith(vi.fn()), { settlement: true, limit: 3 })).toBe(0)
    expect(db.claims()).toBe(1)
    expect(db.writes()).toEqual([])
    expect(log).not.toHaveBeenCalled()
  })

  it('names each blocked reason once per scheduler run, not once per row', async () => {
    const db = database({ pages: [[gone(), malformed], [gone(), gone()], [malformed]] })
    const log = vi.spyOn(console, 'error').mockImplementation(() => {})
    expect(await processTokenDeletions(db.pool, adapterWith(vi.fn()), { limit: 2 })).toBe(0)
    expect(db.claims()).toBe(3)
    expect(db.writes()).toEqual([])
    expect(log.mock.calls.map(([line]) => JSON.parse(line as string))).toEqual([
      { event: 'payment_token_delete_deferred', code: 'payment_token_key_unavailable', key_ids: ['test-k2'], action: 'restore the named payment token key before retrying' },
      { event: 'payment_token_delete_deferred', code: 'payment_token_box_malformed', count: 2, action: 'inspect the malformed payment token deletion boxes' },
    ])
  })
})

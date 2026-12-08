import { chmodSync, mkdirSync, mkdtempSync, rmSync, unlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { Readable } from 'node:stream'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { signServiceRequest } from '@liwan/commercial-contracts/server'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { sealPaymentToken } from '../commercial/payment-token.js'
import { testKeyring } from './helpers/keyring.js'
import { runSharedWorkerMain } from '../shared-worker-main.js'
import { handleInternalEffect, type InternalEffectDeps } from '../shared/internal-effect-server.js'
import { EFFECT_ACTOR, EFFECT_ISSUER, EFFECT_PATH } from '../shared/internal-effect-protocol.js'

const f = vi.hoisted(() => ({
  pool: vi.fn(), requireServing: vi.fn(), query: vi.fn(), end: vi.fn(), charge: vi.fn(), send: vi.fn(),
  storage: vi.fn(), usage: vi.fn(), effect: vi.fn(), effectServer: vi.fn(), shutdown: vi.fn(),
  startPrune: vi.fn(), stopPrune: vi.fn(),
}))
vi.mock('pg', () => ({ Pool: f.pool }))
vi.mock('../db.js', async importOriginal => ({ ...await importOriginal<typeof import('../db.js')>(), requireServingDatabase: f.requireServing }))
vi.mock('../config.js', () => ({ paymentTokenKeyring: () => paymentTokens, getConfig: () => ({
  databaseUrl: 'postgres://runtime@127.0.0.1/fixture', key: 'k'.repeat(40), sharedRuntimeConfigPath: '/scratch/runtime.json', tenantRegistryPath: '/scratch/registry.json',
  tenantStorageEnabled: true, contactNotifyEmail: 'operator@example.test',
  internalEffect: { host: '127.0.0.1', port: 1, key: 'k'.repeat(40), tls: {} },
}) }))
vi.mock('../shared/runtime-config.js', async importOriginal => ({ ...await importOriginal<typeof import('../shared/runtime-config.js')>(),
  loadSharedRuntimeConfig: () => ({ stateDir: scratch }),
}))
vi.mock('../shared/onboarding.js', async importOriginal => ({ ...await importOriginal<typeof import('../shared/onboarding.js')>(), sharedOnboardingEnabled: async () => true }))
vi.mock('../shared/odoo-adapter.js', () => ({
  createOdooAdapter: () => ({ subscriptionRunner: vi.fn(), observeUsage: f.usage, setTenantStatus: vi.fn() }),
  reconcileOdooOnboardings: vi.fn(),
}))
vi.mock('../commercial/payment-adapter.js', async importOriginal => ({ ...await importOriginal<typeof import('../commercial/payment-adapter.js')>(),
  paymentAdapterFromEnv: () => ({ provider: 'moyasar', mode: 'test', chargeToken: f.charge, lookupPayment: vi.fn(), refund: vi.fn(), deleteToken: vi.fn() }),
}))
vi.mock('../commercial/mail-adapter.js', async importOriginal => ({ ...await importOriginal<typeof import('../commercial/mail-adapter.js')>(), mailAdapterFromEnv: () => ({ send: f.send }) }))
vi.mock('../commercial/telegram-adapter.js', () => ({ telegramSenderFromEnv: () => vi.fn() }))
vi.mock('../shared/tenant-storage-runner.js', async importOriginal => ({ ...await importOriginal<typeof import('../shared/tenant-storage-runner.js')>(), createTenantStorageRunner: () => f.storage }))
vi.mock('../shared/tenant-deletion-effects-runner.js', () => ({ createDeletionEffects: () => ({}) }))
vi.mock('../shared/admin-password-runner.js', () => ({ createAdminPasswordRunner: () => f.effect }))
vi.mock('../shared/internal-effect-server.js', async importOriginal => ({ ...await importOriginal<typeof import('../shared/internal-effect-server.js')>(), startInternalEffectServer: f.effectServer }))
vi.mock('../shutdown.js', () => ({ onShutdownSignal: f.shutdown }))
vi.mock('../service-nonces.js', async original => ({ ...await original<typeof import('../service-nonces.js')>(), startServiceNoncePruning: f.startPrune }))

const ID = '11111111-1111-4111-8111-111111111111'
const paymentTokens = testKeyring(9)
const VALID = { commit: 'a'.repeat(40), state: 'committed', at: '2026-12-05T11:00:00.123456+00:00' }
const row = (value?: unknown) => ({ rows: value === undefined ? [] : [value], rowCount: value === undefined ? 0 : 1 })
let scratch: string, permit: string

beforeEach(() => {
  vi.resetAllMocks()
  scratch = mkdtempSync(join(tmpdir(), 'liwan-release-admission-'))
  permit = join(scratch, 'worker-permit')
  vi.stubEnv('LIWAN_LOCAL_WORKER_PERMIT', permit)
  vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
  vi.stubEnv('LIWAN_PAYMENT_RETURN_ORIGINS', 'https://tenant.example.test')
  vi.stubEnv('LIWAN_TENANT_DELETION_ENABLED', 'true')
  vi.stubEnv('LIWAN_COMMERCIAL_RECONCILE_EVERY', '1')
  vi.spyOn(console, 'debug').mockImplementation(() => {})
  f.pool.mockImplementation(function () {
    return { on: vi.fn(), query: f.query, connect: (accept: (error: undefined, client: unknown, release: () => void) => void) => {
      const release = vi.fn()
      accept(undefined, { query: f.query, release }, release)
    }, end: f.end }
  })
  f.requireServing.mockResolvedValue(undefined)
  f.startPrune.mockReturnValue(f.stopPrune)
  f.charge.mockResolvedValue({ outcome: 'unknown' })
  f.send.mockResolvedValue({ accepted: true })
  f.query.mockImplementation(async (sql: string, params?: unknown[]) => {
    if (sql.startsWith('SELECT r.order_id,r.subscription_id FROM renewals')) return row({ order_id: ID, subscription_id: ID })
    if (sql.startsWith('SELECT * FROM subscriptions WHERE id=')) return row({ id: ID, state: 'active', applied_revision_id: ID, customer_id: ID, auto_renew_enabled: true })
    if (sql.includes('AS deleting FROM subscriptions s WHERE s.id=')) return row({ lock: false, deleting: false })
    if (sql.startsWith('SELECT * FROM orders WHERE id=')) return row({ id: ID, payment_state: 'awaiting_payment' })
    if (sql.startsWith('SELECT status,invoice_id FROM renewals WHERE order_id=')) return row({ status: 'invoiced', invoice_id: ID })
    if (sql.startsWith('SELECT * FROM invoices WHERE id=')) return row({ id: ID, total_minor: 1000, currency: 'SAR', exponent: 2, created_at: new Date(0) })
    if (sql.startsWith('SELECT p.auto_renew_allowed')) return row({ auto_renew_allowed: true })
    if (sql.includes('FROM payment_methods WHERE customer_id=')) return row({ id: ID, provider: 'moyasar', mode: 'test', provider_token: sealPaymentToken(paymentTokens, ID, 'synthetic-card').box, exp_month: 12, exp_year: 2099 })
    if (sql.startsWith('SELECT c.tenant_id,b.host')) return row({ tenant_id: ID, host: 'tenant.example.test' })
    if (sql.startsWith('INSERT INTO payment_attempts')) return row({ id: params?.[0] })
    if (sql.includes('UPDATE commercial_outbox o SET') && (params?.[0] as string[])?.includes('contact.notice')) {
      return row({ id: ID, payload: { request_id: ID }, created_at: new Date() })
    }
    if (sql.includes(' FROM public_contact_requests WHERE id=')) return row({ name: 'Test contact', email: 'contact@example.test', message: 'Hello', lang: 'en', utm: {} })
    return row()
  })
})

afterEach(() => {
  rmSync(scratch, { recursive: true, force: true })
  vi.unstubAllEnvs()
  vi.restoreAllMocks()
})

const allow = (state = VALID.state) => writeFileSync(permit, JSON.stringify({ ...VALID, state }))
const writes = () => f.query.mock.calls.map(([sql]) => String(sql))
const noWork = () => {
  expect(f.pool).not.toHaveBeenCalled()
  expect(f.requireServing).not.toHaveBeenCalled()
  expect(f.query).not.toHaveBeenCalled() // Includes shared/storage claims, health writes and commercial jobs.
  expect(f.charge).not.toHaveBeenCalled()
  expect(f.send).not.toHaveBeenCalled()
  expect(f.effectServer).not.toHaveBeenCalled()
  expect(f.storage).not.toHaveBeenCalled()
}

async function authenticatedEffect() {
  const deps: InternalEffectDeps = f.effectServer.mock.calls[0][1]
  const body = JSON.stringify({ tenant_id: ID, admin_login: 'admin@example.test', password: 'synthetic-password', token: 't'.repeat(43) })
  const headers = signServiceRequest({ method: 'POST', path: EFFECT_PATH, body, actor: EFFECT_ACTOR, issuer: EFFECT_ISSUER, key: deps.key })
  const req = Object.assign(Readable.from([body]), { method: 'POST', url: EFFECT_PATH, headers }) as unknown as IncomingMessage
  const res = { writeHead: vi.fn(), end: vi.fn(), once: vi.fn(), off: vi.fn() }
  await handleInternalEffect(req, res as unknown as ServerResponse, deps)
  return res.writeHead.mock.calls[0][0]
}

describe('shared worker release admission', () => {
  it('starts no work on a fresh host or after reboot without a permit', async () => {
    await expect(runSharedWorkerMain()).resolves.toBeUndefined()
    noWork()
    await expect(runSharedWorkerMain()).resolves.toBeUndefined()
    noWork()
  })

  it.each([
    ['malformed JSON', () => writeFileSync(permit, '{')],
    ['unknown state', () => allow('pending')],
    ['invalid UTC date', () => writeFileSync(permit, JSON.stringify({ ...VALID, at: '2026-02-30T00:00:00Z' }))],
    ['extra keys', () => writeFileSync(permit, JSON.stringify({ ...VALID, ignore: true }))],
    ['unreadable', () => { allow(); chmodSync(permit, 0) }],
    ['non-regular', () => mkdirSync(permit)],
  ])('fails closed for %s at the harness path', async (_name, prepare) => {
    prepare()
    await expect(runSharedWorkerMain()).resolves.toBeUndefined()
    noWork()
  })

  it.each(['committed', 'rolled_back'])('dispatches with a valid %s harness permit', async state => {
    allow(state)
    const running = runSharedWorkerMain()
    try {
      await vi.waitFor(() => expect(f.charge).toHaveBeenCalledTimes(1))
      const attempt = f.query.mock.calls.find(([sql]) => sql.startsWith('INSERT INTO payment_attempts'))?.[1]?.[0]
      expect(attempt).toMatch(/^[0-9a-f-]{36}$/)
      expect(f.charge.mock.calls[0][0]).toMatchObject({ given_id: attempt, token: 'synthetic-card' })
      expect(f.requireServing).toHaveBeenCalledTimes(1)
      expect(f.send).toHaveBeenCalledTimes(1)
      expect(writes().some(sql => sql.includes('SELECT queued.id FROM shared_jobs'))).toBe(true)
      expect(writes().some(sql => sql.includes('INSERT INTO service_heartbeats'))).toBe(true)
      expect(writes().some(sql => sql.includes('UPDATE tenant_storage s SET request_id'))).toBe(true)
    } finally { unlinkSync(permit); await running }
    expect(f.end).toHaveBeenCalledTimes(1)
    expect(f.startPrune).toHaveBeenCalledOnce()
    expect(f.stopPrune).toHaveBeenCalledBefore(f.end)
  })

  it('drains an admitted charge, refuses signed effects before nonce writes, then exits without another job', async () => {
    allow()
    let finishCharge!: () => void
    const charge = new Promise<{ outcome: 'unknown' }>(resolve => { finishCharge = () => resolve({ outcome: 'unknown' }) })
    f.charge.mockReturnValue(charge)
    const running = runSharedWorkerMain()
    try {
      await vi.waitFor(() => expect(f.charge).toHaveBeenCalledTimes(1))
      const before = f.query.mock.calls.length
      unlinkSync(permit)
      f.shutdown.mock.calls[0][0]() // The release revokes the permit before stopping the unit.
      expect(await authenticatedEffect()).toBe(503)
      expect(f.query).toHaveBeenCalledTimes(before)
      expect(f.effect).not.toHaveBeenCalled()
      expect(f.end).not.toHaveBeenCalled()
      finishCharge()
      await expect(running).resolves.toBeUndefined()
      expect(writes().slice(before)).toEqual([
        expect.stringMatching(/^UPDATE payment_attempts SET status='unknown'/),
      ])
      expect(f.end).toHaveBeenCalledTimes(1)
    } finally { finishCharge(); rmSync(permit, { force: true }); await running }
  })
})

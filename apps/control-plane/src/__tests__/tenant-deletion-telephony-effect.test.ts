import { describe, expect, it } from 'vitest'
import http from 'node:http'
import type { AddressInfo } from 'node:net'
import { createDeletionEffects } from '../shared/tenant-deletion-effects-runner.js'

const config = {
  installationId: 'del-tel',
  key: 'vendor-test-key-'.repeat(4),
  customerCommercialIssuer: 'del-customer',
  customerCommercialServiceKey: 'customer-test-key-'.repeat(4),
  inventoryPath: '',
  repositoryRoot: '',
  python: 'python3',
  stateDir: '',
} as any
const runtime = { stateDir: '/tmp/liwan-del-tel-test' } as any

const refused = (p: Promise<unknown>) => p.then(() => null, (e: any) => ({ code: e.code ?? e.message }))

describe('createDeletionEffects.cleanTelephony', () => {
  it('skips cleanly as not_configured when telephony env vars are unset', async () => {
    const effects = createDeletionEffects(config, runtime, new AbortController().signal, { env: {} })
    await expect(effects.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} }))
      .resolves.toEqual({ state: 'not_configured' })
  })

  it('calls pbx-agent DELETE /internal/tenants/:tenantId?database=:db with admin token, enforces ownership, and validates replies', async () => {
    const calls: { method?: string; url?: string; token?: string | string[] }[] = []
    let answer = {
      status: 200,
      body: JSON.stringify({ state: 'purged', cell_rows_deleted: 6, queue_rows_deleted: 3, sessions_deleted: 2, recordings_deleted: 1 }),
    }
    const server = http.createServer((req, res) => {
      calls.push({ method: req.method, url: req.url, token: req.headers['x-liwan-pbx-admin-token'] })
      res.writeHead(answer.status, { 'content-type': 'application/json' })
      res.end(answer.body)
    })
    await new Promise<void>(resolve => server.listen(0, '127.0.0.1', resolve))
    try {
      const token = 'pbx-admin-test-token-'.repeat(2)
      const env = {
        LIWAN_TELEPHONY_AGENT_URL: `http://127.0.0.1:${(server.address() as AddressInfo).port}/`,
        LIWAN_TELEPHONY_ADMIN_TOKEN: token,
      }
      const effects = createDeletionEffects(config, runtime, new AbortController().signal, { env })

      await expect(effects.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} }))
        .resolves.toEqual({
          state: 'purged',
          cell_rows_deleted: 6,
          queue_rows_deleted: 3,
          sessions_deleted: 2,
          recordings_deleted: 1,
        })
      expect(calls).toEqual([{ method: 'DELETE', url: '/internal/tenants/acme?database=liwan_acme', token }])

      answer = {
        status: 200,
        body: JSON.stringify({ state: 'absent', cell_rows_deleted: 0, queue_rows_deleted: 0, sessions_deleted: 0, recordings_deleted: 0 }),
      }
      await expect(effects.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} }))
        .resolves.toEqual({
          state: 'absent',
          cell_rows_deleted: 0,
          queue_rows_deleted: 0,
          sessions_deleted: 0,
          recordings_deleted: 0,
        })

      // Non-200 or malformed response fails closed.
      answer = { status: 403, body: '{"detail":"Forbidden"}' }
      expect(await refused(effects.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} })))
        .toEqual({ code: 'telephony_purge_failed' })

      answer = { status: 200, body: '{"state":"purged","cell_rows_deleted":"bad"}' }
      expect(await refused(effects.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} })))
        .toEqual({ code: 'telephony_purge_failed' })

      // Ownership lost before request: nothing is sent.
      const before = calls.length
      expect(await refused(effects.cleanTelephony({
        tenantId: 'acme',
        database: 'liwan_acme',
        assertOwned: async () => { throw new Error('deletion_lease_lost') },
      }))).toEqual({ code: 'deletion_lease_lost' })
      expect(calls.length).toBe(before)

      // Half-set or malformed settings fail closed with telephony_settings_invalid, never silent skip.
      for (const bad of [
        { LIWAN_TELEPHONY_AGENT_URL: env.LIWAN_TELEPHONY_AGENT_URL },
        { LIWAN_TELEPHONY_ADMIN_TOKEN: token },
        { ...env, LIWAN_TELEPHONY_ADMIN_TOKEN: 'short' },
        { ...env, LIWAN_TELEPHONY_ADMIN_TOKEN: `${token} space` },
        { ...env, LIWAN_TELEPHONY_AGENT_URL: 'ftp://pbx.invalid' },
        { ...env, LIWAN_TELEPHONY_AGENT_URL: 'http://user:pass@127.0.0.1:8601' },
      ]) {
        const broken = createDeletionEffects(config, runtime, new AbortController().signal, { env: bad })
        expect(await refused(broken.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} })))
          .toEqual({ code: 'telephony_settings_invalid' })
      }
    } finally {
      await new Promise(resolve => server.close(resolve))
    }

    // Unreachable / closed telephony endpoint throws telephony_purge_unreachable.
    const deadServer = http.createServer((_req, res) => res.end())
    await new Promise<void>(resolve => deadServer.listen(0, '127.0.0.1', resolve))
    const closedPort = (deadServer.address() as AddressInfo).port
    await new Promise<void>(resolve => deadServer.close(() => resolve()))
    const unreachable = createDeletionEffects(config, runtime, new AbortController().signal, {
      env: {
        LIWAN_TELEPHONY_AGENT_URL: `http://127.0.0.1:${closedPort}`,
        LIWAN_TELEPHONY_ADMIN_TOKEN: 'pbx-admin-test-token-'.repeat(2),
      },
    })
    expect(await refused(unreachable.cleanTelephony({ tenantId: 'acme', database: 'liwan_acme', assertOwned: async () => {} })))
      .toEqual({ code: 'telephony_purge_unreachable' })
  })
})

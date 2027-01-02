import { fixtureAuthority } from '../../__tests__/helpers.js'
import { mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, describe, expect, it } from 'vitest'
import type { Pool } from 'pg'
import { platformSubscriptionStateSchema } from '@liwan/commercial-contracts/platform/read'
import { MAPPING } from '../../../billing-source/__tests__/support.js'
import { createSubscriptionRoutes } from '../subscriptions.js'

// The answer's assembly on a stub pool; `subscriptions.live.test.ts` runs the same route on PostgreSQL.
const tenant = '11111111-1111-4111-8111-111111111111'
const releaseId = (n: number) => `00000000-0000-4000-8000-00000000000${n}`
const at = (day: number) => new Date(Date.UTC(2026, 0, day))

const directory = mkdtempSync(join(tmpdir(), 'platform-subscriptions-'))
const mappingPath = join(directory, 'mapping.json')
writeFileSync(mappingPath, JSON.stringify(MAPPING))
afterAll(() => { rmSync(directory, { recursive: true, force: true }) })

const feature = (key: string, parent?: string) => ({ key, kind: 'boolean', selectable: true, requires: [], enforcement_refs: [], ...(parent ? { parent } : {}) })
const application = (id: string) => ({
  id, name_ar: id, name_en: id, modules: [], requires_apps: [], conflicts_with_apps: [], selectable: true,
  features: [feature(`${id}.enabled`), feature(`${id}.extra.enabled`, `${id}.enabled`), { ...feature(`${id}.extra.limit`, `${id}.enabled`), kind: 'limit' }],
})
const catalog = {
  id: releaseId(9), catalog_version: 'v1', source_digest: 'a'.repeat(64), artifact_digest: 'b'.repeat(64), base_modules: [],
  applications: [application('crm'), application('people')], created_at: at(1),
}
const workspace = {
  id: tenant, name: 'Acme', commercial_mode: 'saas', hosting_model: 'shared_managed', inventory_target: 'shared-a', catalog_version: null, catalog_tier: null, status: 'active',
  desired_policy: null, observed_policy: null, policy_revision: null, health_checked_at: null, operations_enabled: true, created_at: at(1), customer_id: null,
}
const subscription = {
  subscription_id: '41', revision: 2, status: 'active', control_tenant_id: tenant, hold: null, held_since: null,
  lines: [{ product_code: 'APP-CRM', quantity: 1 }, { product_code: 'NOT-MAPPED', quantity: 3 }],
}
/** A release row as the query answers it: the total and the first application come with every row. */
const release = (n: number, createdDay: number, appliedDay: number | null, total: number, firstDay: number | null) =>
  ({ id: releaseId(n), source: 'billing_source', created_at: at(createdDay), applied_at: appliedDay ? at(appliedDay) : null, total, first_applied_at: firstDay ? at(firstDay) : null })

function stubPool(rows: { subscription?: object; releases?: object[]; applications?: object[] }): Pool {
  const answers: [RegExp, object[]][] = [
    [/FROM billing_source_subscriptions/, rows.subscription ? [rows.subscription] : []],
    [/FROM tenants t/, [workspace]],
    [/FROM shared_registry_bindings/, [{ host: 'acme.example.test' }]],
    [/FROM entitlement_state/, [{ source: 'billing_source', status: 'active', suspension_reason: null, release_id: releaseId(2), applied_at: at(5), features: { 'crm.enabled': true, note: 'x' } }]],
    [/FROM entitlement_releases/, rows.releases ?? []],
    [/FROM usage_snapshots/, [{ observed_at: at(6), metrics: { 'users.limit': 2, 'storage.limit_mb': null } }]],
    [/FROM catalog_releases/, [{ ...catalog, applications: rows.applications ?? catalog.applications }]],
  ]
  return { query: async (text: string) => { const found = answers.find(([pattern]) => pattern.test(text))![1]; return { rows: found, rowCount: found.length } } } as unknown as Pool
}

async function ask(pool: Pool, path: string | undefined = mappingPath) {
  const [route] = createSubscriptionRoutes(() => ({ billingSourceMappingPath: path }))
  const match = route!.pattern.exec('/v1/platform/subscriptions/41/state')!
  return platformSubscriptionStateSchema.parse((await route!.handler({ pool, actor: fixtureAuthority(1), match, input: {} })).data)
}

describe('platform read: subscriptions.state', () => {
  it('assembles the delivered workspace, its releases and the modules of the mapped applications only', async () => {
    const data = await ask(stubPool({ subscription, releases: [release(3, 4, 4, 30, 2), release(2, 3, 5, 30, 2)] }))
    expect(data).toMatchObject({
      subscription_id: 41, source: 'billing_source', workspace: { id: tenant, host: 'acme.example.test' },
      applied: { release_id: releaseId(2), features: { 'crm.enabled': true } }, usage: { metrics: { 'users.limit': 2 } },
      releases_total: 30, first_applied_at: at(2).toISOString(), mapping_available: true,
      product_lines: [{ product_code: 'APP-CRM', quantity: 1, kind: 'app', application: 'crm' }, { product_code: 'NOT-MAPPED', quantity: 3, kind: null, application: null }],
    })
    expect(data.releases.map(item => item.release_id)).toEqual([releaseId(3), releaseId(2)])
    expect(data.module_catalog!.applications).toEqual([{ id: 'crm', name_ar: 'crm', name_en: 'crm', modules: [{ key: 'crm.extra.enabled', parent: 'crm.enabled', requires: [] }], limits: ['crm.extra.limit'] }])
  })

  it('lists the limit keys of each application in catalog order, without the derived ones', async () => {
    const limit = (key: string) => ({ ...feature(key, 'crm.enabled'), kind: 'limit' })
    const crm = { ...application('crm'), features: [feature('crm.enabled'), limit('crm.zulu.limit'), limit('users.limit'), limit('crm.alpha.limit')] }
    const people = { ...application('people'), features: [feature('people.enabled')] }
    const lines = [{ product_code: 'APP-CRM', quantity: 1 }, { product_code: 'APP-PEOPLE', quantity: 1 }]
    const data = await ask(stubPool({ subscription: { ...subscription, lines }, applications: [crm, people] }))
    expect(data.module_catalog!.applications.map(app => [app.id, app.limits])).toEqual([['crm', ['crm.zulu.limit', 'crm.alpha.limit']], ['people', []]])
  })

  it('has a null first_applied_at when nothing was applied', async () => {
    expect((await ask(stubPool({ subscription, releases: [release(1, 2, null, 1, null)] }))).first_applied_at).toBeNull()
  })

  it('answers an unbound subscription with its hold and no workspace', async () => {
    const data = await ask(stubPool({ subscription: { ...subscription, control_tenant_id: null, hold: 'unbound', held_since: at(2) } }))
    expect(data).toMatchObject({ hold: { reason: 'unbound', refusal: null, held_since: at(2).toISOString() }, source: null, workspace: null, applied: null, usage: null, releases: [], releases_total: 0, first_applied_at: null })
  })

  it('names no application without an operator mapping', async () => {
    const data = await ask(stubPool({ subscription }), '')
    expect(data).toMatchObject({ mapping_available: false, module_catalog: { applications: [] } })
    expect(data.product_lines.map(line => line.application)).toEqual([null, null])
  })

  it('degrades to an unnamed answer when the mapping file cannot be read', async () => {
    const partial = join(directory, 'partial.json')
    writeFileSync(partial, '{"version":1,')
    const data = await ask(stubPool({ subscription }), partial)
    expect(data).toMatchObject({ mapping_available: false, module_catalog: { applications: [] } })
  })

  it('answers not_found for an unknown subscription', async () => {
    await expect(ask(stubPool({}))).rejects.toMatchObject({ code: 'not_found', status: 404 })
  })
})

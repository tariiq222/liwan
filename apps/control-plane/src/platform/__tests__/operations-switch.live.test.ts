import { actorLabelFor } from './helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../../db.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { expectRefusedWithout } from '../read/__tests__/refusal.js'
import { askAs, grantedActor } from '../read/__tests__/workspace-fixtures.js'
import { probeReadOnly } from '../read/__tests__/read-only-pool.js'
import { OPERATIONS_SWITCH_ROUTES } from '../operations-switch.js'

const reason = 'Jobs are failing on this workspace'
const path = (workspace: string, tail = '') => `/v1/platform/workspaces/${workspace}/operations-switch${tail}`

describe.skipIf(!url)('platform operations switch (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  async function workspaceWith({ enabled = true, hosting = 'shared_managed', status = 'active' } = {}) {
    const id = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled,status) VALUES($1,'Operations switch','saas',$2,$3,$4,$5)",
      [id, hosting, `t${id.replaceAll('-', '')}`, enabled, status])
    return id
  }
  const manager = () => grantedActor(pool, 'operations.manage')
  const set = (actor: number, workspace: string, enabled: boolean) => askAs(pool, actor, path(workspace, '/set'), { enabled, reason })
  const read = async (workspace: string) => (await askAs(pool, await manager(), path(workspace))).data
  const stored = async (workspace: string) => (await pool.query('SELECT operations_enabled FROM tenants WHERE id=$1', [workspace])).rows[0].operations_enabled
  const written = async (workspace: string) => (await pool.query('SELECT actor,action,reason FROM audit_events WHERE subject=$1 ORDER BY created_at', [workspace])).rows
  const refusal = (status: number, code: string) => ({ status, data: { code, message: code } })

  it('is turned off and on as the Liwan user, and a repeat of either changes nothing', async () => {
    const workspace = await workspaceWith()
    const actor = await manager()
    const answer = (enabled: boolean, changed: boolean) => ({ status: 200, data: { workspace_id: workspace, enabled, changed } })
    const off = { actor: (await actorLabelFor(pool, actor, 'operations.manage', false)), action: 'tenant.operations.disabled', reason }
    expect(await read(workspace)).toEqual({ workspace_id: workspace, enabled: true })
    expect(await set(actor, workspace, true)).toEqual(answer(true, false))
    expect(await written(workspace)).toEqual([])
    expect(await set(actor, workspace, false)).toEqual(answer(false, true))
    expect(await set(actor, workspace, false)).toEqual(answer(false, false))
    expect(await read(workspace)).toEqual({ workspace_id: workspace, enabled: false })
    expect(await stored(workspace)).toBe(false)
    expect(await written(workspace)).toEqual([off])
    expect(await set(actor, workspace, true)).toEqual(answer(true, true))
    expect(await stored(workspace)).toBe(true)
    expect(await written(workspace)).toEqual([off, { actor: (await actorLabelFor(pool, actor, 'operations.manage', false)), action: 'tenant.operations.enabled', reason }])
  })

  it('reports the change to one of two calls made at once', async () => {
    const workspace = await workspaceWith()
    const actor = await manager()
    const answers = await Promise.all([set(actor, workspace, false), set(actor, workspace, false)])
    expect(answers.map(answer => (answer.data as { changed: boolean }).changed).sort()).toEqual([false, true])
    expect(await written(workspace)).toHaveLength(1)
  })

  it('answers 404 for an unknown workspace on both routes', async () => {
    const unknown = randomUUID()
    expect(await askAs(pool, await manager(), path(unknown))).toEqual(refusal(404, 'not_found'))
    expect(await set(await manager(), unknown, false)).toEqual(refusal(404, 'not_found'))
    expect(await written(unknown)).toEqual([])
  })

  it.each([
    { name: 'dedicated_managed', fixture: { hosting: 'dedicated_managed' }, code: 'tenant_hosted_elsewhere' },
    { name: 'customer_hosted', fixture: { hosting: 'customer_hosted' }, code: 'tenant_hosted_elsewhere' },
    { name: 'hosted elsewhere and being deleted', fixture: { hosting: 'dedicated_managed', status: 'deleting' }, code: 'tenant_hosted_elsewhere' },
    { name: 'being deleted', fixture: { status: 'deleting' }, code: 'tenant_retiring' },
    { name: 'deleted', fixture: { status: 'deleted' }, code: 'tenant_retiring' },
  ])('refuses to set a workspace that is $name, writing nothing, and still reads it', async ({ fixture, code }) => {
    const actor = await manager()
    for (const enabled of [true, false]) {
      const workspace = await workspaceWith({ ...fixture, enabled })
      for (const wanted of [true, false]) expect(await set(actor, workspace, wanted)).toEqual(refusal(409, code))
      expect(await stored(workspace)).toBe(enabled)
      expect(await written(workspace)).toEqual([])
      expect(await read(workspace)).toEqual({ workspace_id: workspace, enabled })
    }
  })

  it.each(['deleting', 'deleted'])('refuses to set a workspace whose deletion request is %s while its status is still active, writing nothing', async state => {
    const actor = await manager()
    for (const enabled of [true, false]) {
      const workspace = await workspaceWith({ enabled })
      const customer = randomUUID()
      await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Operations switch customer',$2)", [customer, workspace])
      await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,committed_at,deleted_at,plan,plan_digest,renewal_outcome,renewal_refusal)
        VALUES($1,$2,$3,now(),'t',now(),'t',now(),now(),now(),now(),CASE WHEN $3='deleted' THEN now() END,CASE WHEN $3='deleted' THEN now() END,'{}'::jsonb,$4,'not_cancellable','no_subscription')`, [randomUUID(), customer, state, 'a'.repeat(64)])
      for (const wanted of [true, false]) expect(await set(actor, workspace, wanted)).toEqual(refusal(409, 'tenant_retiring'))
      expect(await stored(workspace)).toBe(enabled)
      expect(await written(workspace)).toEqual([])
    }
  })

  it('refuses both routes without operations.manage with 403 and an audit row, and does nothing', async () => {
    const workspace = await workspaceWith()
    await expectRefusedWithout(pool, 'operations.manage', path(workspace), 'workspaces.operations_switch', workspace)
    await expectRefusedWithout(pool, 'operations.manage', path(workspace, '/set'), 'workspaces.operations_switch.set', workspace, { enabled: false, reason })
    expect(await stored(workspace)).toBe(true)
    expect(await written(workspace)).toEqual([])
  })

  it('refuses a set without a reason, writing nothing', async () => {
    const workspace = await workspaceWith()
    const actor = await manager()
    for (const input of [{ enabled: false }, { enabled: false, reason: '  a  ' }]) {
      expect(await askAs(pool, actor, path(workspace, '/set'), input)).toMatchObject({ status: 422, data: { code: 'invalid', field: 'reason' } })
    }
    expect(await stored(workspace)).toBe(true)
    expect(await written(workspace)).toEqual([])
  })

  it('the read runs no statement that is not a plain read', async () => {
    const workspace = await workspaceWith()
    const probe = await probeReadOnly(OPERATIONS_SWITCH_ROUTES.find(route => route.name === 'workspaces.operations_switch')!, pool, path(workspace), {})
    expect(probe).toMatchObject({ violations: [], answer: { status: 200 } })
  })
})

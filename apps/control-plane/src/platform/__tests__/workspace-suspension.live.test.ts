import { actorLabelFor } from './helpers.js'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate, transaction } from '../../db.js'
import { declareWriter } from '../../entitlements/source.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { askAs, auditRows, grantedActor } from '../read/__tests__/workspace-fixtures.js'
import { probeReadOnly } from '../read/__tests__/read-only-pool.js'
import { WORKSPACE_SUSPENSION_ROUTES } from '../workspace-suspension.js'

const reason = 'Reported for abuse'
const SOURCES = ['billing', 'billing_source', 'manual'] as const
type Source = typeof SOURCES[number]
type Status = 'active' | 'vendor' | 'non_payment' | 'ended'

describe.skipIf(!url)('platform workspace suspension (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  async function bareWorkspace(hosting = 'shared_managed') {
    const workspace = randomUUID(), customer = randomUUID()
    await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Suspension','saas',$2,$3,true)", [workspace, hosting, `t${workspace.replaceAll('-', '')}`])
    await pool.query("INSERT INTO customers(id,name,tenant_id) VALUES($1,'Suspension customer',$2)", [customer, workspace])
    return { workspace, customer }
  }
  /** A workspace the source feeds, in the given status; billing's is written by its subscription. */
  async function workspaceFedBy(source: Source, status: Status = 'active', hosting?: string) {
    const made = await bareWorkspace(hosting)
    const subscription = randomUUID()
    if (source === 'billing') {
      await pool.query('INSERT INTO subscriptions(id,customer_id,tenant_id,state,manual_suspension) VALUES($1,$2,$3,$4,$5)', [subscription, made.customer, made.workspace, status === 'active' ? 'active' : 'suspended', status === 'vendor'])
    } else await transaction(pool, async client => {
      await declareWriter(client, source)
      await client.query('INSERT INTO entitlement_state(control_tenant_id,source) VALUES($1,$2)', [made.workspace, source])
      if (status !== 'active') await client.query("UPDATE entitlement_state SET status=$2,suspension_reason=$3,ended_at=CASE WHEN $2='ended' THEN now() END WHERE control_tenant_id=$1",
        [made.workspace, status === 'ended' ? 'ended' : 'suspended', status === 'ended' ? null : status])
    })
    return { ...made, subscription, subject: source === 'billing' ? subscription : made.workspace }
  }
  const retire = (customer: string) => pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal)
    VALUES($1,$2,'deleting',now(),'t',now(),'t',now(),now(),now(),now(),'{}'::jsonb,$3,'not_cancellable','no_subscription')`, [randomUUID(), customer, 'a'.repeat(64)])

  const path = (workspace: string, tail: string) => `/v1/platform/workspaces/${workspace}/${tail}`
  const move = (actor: number, workspace: string, tail: 'suspend' | 'resume', on = pool) => askAs(on, actor, path(workspace, tail), { reason })
  const read = async (workspace: string) => (await askAs(pool, await grantedActor(pool), path(workspace, 'suspension'))).data
  const refusal = (status: number, code: string) => ({ status, data: { code, message: code } })
  const written = async (subject: string) => (await pool.query('SELECT actor,action,reason,metadata FROM audit_events WHERE subject=$1 ORDER BY created_at', [subject])).rows

  describe.each(SOURCES)('a workspace fed by %s', source => {
    const active = (workspace_id: string) => ({ workspace_id, source, status: 'active', suspension_reason: null })
    const suspended = (workspace_id: string) => ({ workspace_id, source, status: 'suspended', suspension_reason: 'vendor' })
    const expected = async (actor: number, moved: 'suspended' | 'resumed') => source === 'billing'
      ? { actor: (await actorLabelFor(pool, actor, 'workspaces.suspend', false)), action: `subscription.${moved}`, reason: 'vendor_decision', metadata: expect.objectContaining({ operator_reason: reason }) }
      : { actor: (await actorLabelFor(pool, actor, 'workspaces.suspend', false)), action: `tenant.vendor_${moved}`, reason, metadata: { source } }

    it('is suspended and resumed as the Liwan user, and a repeat of either changes nothing', async () => {
      const { workspace, subject } = await workspaceFedBy(source)
      const actor = await grantedActor(pool, 'workspaces.suspend')
      expect(await read(workspace)).toEqual(active(workspace))
      expect(await move(actor, workspace, 'suspend')).toEqual({ status: 200, data: { ...suspended(workspace), changed: true } })
      expect(await move(actor, workspace, 'suspend')).toEqual({ status: 200, data: { ...suspended(workspace), changed: false } })
      expect(await read(workspace)).toEqual(suspended(workspace))
      expect(await written(subject)).toEqual([await expected(actor, 'suspended')])
      expect(await move(actor, workspace, 'resume')).toEqual({ status: 200, data: { ...active(workspace), changed: true } })
      expect(await move(actor, workspace, 'resume')).toEqual({ status: 200, data: { ...active(workspace), changed: false } })
      expect(await read(workspace)).toEqual(active(workspace))
      expect(await written(subject)).toEqual([await expected(actor, 'suspended'), await expected(actor, 'resumed')])
    })

    it('is not suspended by the vendor on top of a non-payment suspension', async () => {
      const { workspace, subject } = await workspaceFedBy(source, 'non_payment')
      expect(await move(await grantedActor(pool, 'workspaces.suspend'), workspace, 'suspend')).toEqual(refusal(409, 'workspace_not_suspendable'))
      expect(await read(workspace)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
      expect(await written(subject)).toEqual([])
    })

    it('is refused both ways while it is being deleted', async () => {
      const actor = await grantedActor(pool, 'workspaces.suspend')
      for (const [status, tail] of [['active', 'suspend'], ['vendor', 'resume']] as const) {
        const { workspace, customer, subject } = await workspaceFedBy(source, status)
        await retire(customer)
        expect(await move(actor, workspace, tail)).toEqual(refusal(409, 'tenant_retiring'))
        expect(await written(subject)).toEqual([])
      }
    })

    it.each(['dedicated_managed', 'customer_hosted'])('is refused both ways when it is %s, with nothing written', async hosting => {
      const actor = await grantedActor(pool, 'workspaces.suspend')
      for (const [status, tail] of [['active', 'suspend'], ['vendor', 'resume'], ['vendor', 'suspend'], ['active', 'resume']] as const) {
        const { workspace, subject } = await workspaceFedBy(source, status, hosting)
        const before = await read(workspace)
        expect(await move(actor, workspace, tail)).toEqual(refusal(409, 'tenant_hosted_elsewhere'))
        expect(await read(workspace)).toEqual(before)
        expect(await written(subject)).toEqual([])
      }
    })
  })

  it.each(['billing_source', 'manual'] as const)('leaves a non-payment suspension of a %s workspace to its source and refuses an ended one', async source => {
    const actor = await grantedActor(pool, 'workspaces.suspend')
    const unpaid = await workspaceFedBy(source, 'non_payment'), ended = await workspaceFedBy(source, 'ended')
    expect(await move(actor, unpaid.workspace, 'resume')).toEqual(refusal(409, 'workspace_not_suspended'))
    expect(await move(actor, ended.workspace, 'resume')).toEqual(refusal(409, 'workspace_not_suspended'))
    expect(await move(actor, ended.workspace, 'suspend')).toEqual(refusal(409, 'workspace_not_suspendable'))
    expect(await read(unpaid.workspace)).toMatchObject({ status: 'suspended', suspension_reason: 'non_payment' })
    expect(await read(ended.workspace)).toMatchObject({ status: 'ended' })
    expect([...await written(unpaid.workspace), ...await written(ended.workspace)]).toEqual([])
  })

  it('resumes a billing workspace suspended for non-payment, as the vendor always could', async () => {
    const { workspace } = await workspaceFedBy('billing', 'non_payment')
    expect(await move(await grantedActor(pool, 'workspaces.suspend'), workspace, 'resume')).toMatchObject({ status: 200, data: { status: 'active', changed: true } })
  })

  it('reads a workspace nothing has fed yet as billing\'s without a status, and refuses both moves on it', async () => {
    const { workspace } = await bareWorkspace()
    const actor = await grantedActor(pool, 'workspaces.suspend')
    expect(await read(workspace)).toEqual({ workspace_id: workspace, source: 'billing', status: null, suspension_reason: null })
    expect(await move(actor, workspace, 'suspend')).toEqual(refusal(409, 'workspace_not_suspendable'))
    expect(await move(actor, workspace, 'resume')).toEqual(refusal(409, 'workspace_not_suspended'))
  })

  /** A pool that answers the first `seen.length` subscription reads with what they give, and every later read with what is stored. */
  const afterStaleReads = (seen: ((read: () => Promise<unknown>) => Promise<unknown>)[]) => new Proxy(pool, { get(target, property) {
    if (property === 'query') return (text: string, values?: unknown[]) => {
      const stale = /FROM subscriptions WHERE tenant_id/.test(text) ? seen.shift() : undefined
      return stale ? stale(() => target.query(text, values)) : target.query(text, values)
    }
    const value = Reflect.get(target, property)
    return typeof value === 'function' ? value.bind(target) : value
  } })
  const readAs = (row: object) => async () => ({ rows: [row], rowCount: 1 })

  describe.each(SOURCES)('two identical calls at once on a workspace fed by %s', source => {
    it.each([['suspend', 'active'], ['resume', 'vendor']] as const)('%s answers one change and one repeat', async (tail, status) => {
      const { workspace, subject } = await workspaceFedBy(source, status)
      const actor = await grantedActor(pool, 'workspaces.suspend')
      // Billing's subscription read of both calls answers before either goes on to move it.
      let waiting = 2
      let open!: () => void
      const bothRead = new Promise<void>(resolve => { open = resolve })
      const together = async (run: () => Promise<unknown>) => {
        const result = await run()
        if (--waiting === 0) open()
        await bothRead
        return result
      }
      const on = afterStaleReads([together, together])
      const answers = await Promise.all([move(actor, workspace, tail, on), move(actor, workspace, tail, on)])
      expect(answers.map(answer => answer.status)).toEqual([200, 200])
      expect(answers.map(answer => (answer.data as { changed: boolean }).changed).sort()).toEqual([false, true])
      expect(await written(subject)).toHaveLength(1)
    })
  })

  it.each([
    { tail: 'suspend', status: 'vendor', seen: { state: 'active', manual_suspension: false } },
    { tail: 'resume', status: 'active', seen: { state: 'suspended', manual_suspension: true } },
  ] as const)('$tail answers unchanged when another operator made the same move after the subscription was read', async ({ tail, status, seen }) => {
    const { workspace, subscription } = await workspaceFedBy('billing', status)
    const on = afterStaleReads([readAs({ id: subscription, ...seen })])
    expect(await move(await grantedActor(pool, 'workspaces.suspend'), workspace, tail, on)).toMatchObject({ status: 200, data: { changed: false } })
    expect(await written(subscription)).toEqual([])
  })

  it('suspend is still refused when the subscription was suspended for non-payment after it was read', async () => {
    const { workspace, subscription } = await workspaceFedBy('billing', 'non_payment')
    const on = afterStaleReads([readAs({ id: subscription, state: 'active', manual_suspension: false })])
    expect(await move(await grantedActor(pool, 'workspaces.suspend'), workspace, 'suspend', on)).toEqual(refusal(409, 'workspace_not_suspendable'))
    expect(await written(subscription)).toEqual([])
  })

  it.each([['suspend', 'workspaces.suspend', { reason }], ['resume', 'workspaces.suspend', { reason }], ['suspension', 'workspaces.read', {}]] as const)('%s is refused without %s, with an audit row, and answers 404 for an unknown workspace', async (tail, capability, input) => {
    const { workspace, subject } = await workspaceFedBy('manual')
    const without = await grantedActor(pool, capability === 'workspaces.read' ? 'workspaces.suspend' : 'workspaces.read')
    expect(await askAs(pool, without, path(workspace, tail), input)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
    expect(await auditRows(pool, without)).toEqual([{ capability, method: 'POST', route: `workspaces.${tail}`, target: workspace, result: 'refused', status: 403, code: 'forbidden' }])
    expect(await written(subject)).toEqual([])
    expect(await askAs(pool, await grantedActor(pool, capability), path(randomUUID(), tail), input)).toEqual(refusal(404, 'not_found'))
  })

  it('the read runs no statement that is not a plain read', async () => {
    const { workspace } = await workspaceFedBy('manual')
    const probe = await probeReadOnly(WORKSPACE_SUSPENSION_ROUTES.find(route => route.name === 'workspaces.suspension')!, pool, path(workspace, 'suspension'), {})
    expect(probe).toMatchObject({ violations: [], answer: { status: 200 } })
  })
})

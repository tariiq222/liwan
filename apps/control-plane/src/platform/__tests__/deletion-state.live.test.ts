import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { withdrawDeletion } from '../../commercial/tenant-deletion.js'
import { tenantDeletionRunOf } from '../../commercial/tenant-deletion-read.js'
import { migrate } from '../../db.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { askAs, databaseMarker, expectInvalidInput, expectNoMarker, expectRefusedWithoutCapability, grantedActor, insertBinding, insertCustomer, insertWorkspace, marker } from '../read/__tests__/workspace-fixtures.js'
import { probeReadOnly } from '../read/__tests__/read-only-pool.js'
import { DELETION_STATE_ROUTES } from '../deletion-state.js'

describe.skipIf(!url)('platform deletion state (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 4 })
  beforeAll(async () => { await migrate(pool) })
  afterAll(async () => { await pool.end() })

  const path = (customer: string) => `/v1/platform/workspaces/${customer}/deletion/state`

  /** A customer whose workspace is being deleted; every value the answer must not carry is a marker. */
  async function deleting() {
    const host = `${databaseMarker().replace('_', '-')}.test`, database = databaseMarker(), digest = randomUUID().replaceAll('-', '').repeat(2)
    const texts = { name: marker('customer'), login: marker('login'), asker: marker('asker'), intent: marker('intent'), evidence: marker('evidence') }
    const workspace = await insertWorkspace(pool)
    const customer = await insertCustomer(pool, workspace, [texts.name, texts.login])
    const slug = await insertBinding(pool, workspace, host, database)
    const plan = { effect: { database, host, tenantId: slug, customerName: texts.name, backupIds: [randomUUID()], restoreCopies: [databaseMarker()] }, cardIds: [], relay: { tenantId: slug }, offsite: { prefix: slug } }
    const request = randomUUID()
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,due_marked_at,hold_until,deleting_at,plan,plan_digest,renewal_outcome,renewal_refusal,stuck_at,stuck_code)
      VALUES($1,$2,'deleting',now(),$3,now(),$3,now(),now(),now(),now(),$4,$5,'not_cancellable','no_subscription',now(),'stop_access:step_failed')`, [request, customer, texts.asker, plan, digest])
    await pool.query(`INSERT INTO tenant_deletion_steps(request_id,step,state,intent,attempts,failures,started_at,finished_at,next_attempt_at,error_code,evidence)
      VALUES($1,'preflight','done',$2,1,0,now() - interval '1 minute',now(),NULL,NULL,$3),($1,'stop_access','failed',$2,3,2,now(),NULL,now(),'step_failed',$3)`, [request, texts.intent, { host, database, note: texts.evidence }])
    return { customer, request, markers: [host, database, digest, slug, ...Object.values(texts), ...plan.effect.backupIds, ...plan.effect.restoreCopies] }
  }

  it('answers dates, checks and steps by code, and leaks no host, database, digest, plan, intent, evidence or name', async () => {
    const { customer, request, markers } = await deleting()
    const answer = await askAs(pool, await grantedActor(pool), path(customer))
    expect(answer).toMatchObject({ status: 200, data: { deletion: { id: request, state: 'deleting', withdrawn_at: null, withdrawn_by: null, committed_at: null, deleted_at: null, stuck_code: 'stop_access:step_failed' } } })
    const { deletion } = answer.data as { deletion: { prechecks: { blocked_by: string; checks: { code: string; ok: boolean }[] }; steps: Record<string, unknown>[] } }
    expect(deletion.steps).toEqual([
      { step: 'preflight', state: 'done', attempts: 1, failures: 0, started_at: expect.any(String), finished_at: expect.any(String), next_attempt_at: null, error_code: null },
      { step: 'stop_access', state: 'failed', attempts: 3, failures: 2, started_at: expect.any(String), finished_at: null, next_attempt_at: expect.any(String), error_code: 'step_failed' },
    ])
    expect(deletion.prechecks.blocked_by).toBe('due_notice_delivered')
    expect(deletion.prechecks.checks).toContainEqual({ code: 'binding_found', ok: true })
    expectNoMarker(answer, markers)
    // The markers are real: the run the answer is built from does carry the host, the database, the digest and the evidence.
    const run = JSON.stringify(await tenantDeletionRunOf(pool, customer, { enabled: false, reason: null }))
    for (const value of markers.slice(0, 3)) expect(run).toContain(value)
  })

  it('answers a withdrawn request without the reason typed for it, and null for a customer who never asked', async () => {
    const workspace = await insertWorkspace(pool)
    const customer = await insertCustomer(pool, workspace, ['Withdrawn customer'])
    const actor = await grantedActor(pool)
    expect(await askAs(pool, actor, path(customer))).toEqual({ status: 200, data: { deletion: null } })
    const typed = marker('withdraw-reason')
    await pool.query(`INSERT INTO tenant_deletion_requests(id,customer_id,state,requested_at,requested_by,confirmed_at,confirmed_by,due_at,renewal_outcome,renewal_refusal)
      VALUES($1,$2,'confirmed',now(),'t',now(),'t',now(),'not_cancellable','no_subscription')`, [randomUUID(), customer])
    await withdrawDeletion(pool, { customer_id: customer, by: 'vendor', actor: 'platform:1', client_address: null, reason: typed })
    const answer = await askAs(pool, actor, path(customer))
    expect(answer).toMatchObject({ status: 200, data: { deletion: { state: 'withdrawn', withdrawn_by: 'vendor', prechecks: { blocked_by: null, checks: [] }, steps: [] } } })
    expectNoMarker(answer, [typed])
  })

  it('is refused without workspaces.read, with an audit row, and refuses any input', async () => {
    const { customer } = await deleting()
    await expectRefusedWithoutCapability(pool, path(customer), 'workspaces.deletion.state', customer)
    await expectInvalidInput(pool, await grantedActor(pool), path(customer), { evidence: true })
  })

  it('answers 404 for an unknown customer, a workspace id included', async () => {
    const actor = await grantedActor(pool)
    for (const id of [randomUUID(), await insertWorkspace(pool)]) expect(await askAs(pool, actor, path(id))).toEqual({ status: 404, data: { code: 'not_found', message: 'not_found' } })
  })

  it('runs no statement that is not a plain read', async () => {
    const { customer } = await deleting()
    expect(await probeReadOnly(DELETION_STATE_ROUTES[0]!, pool, path(customer), {})).toMatchObject({ violations: [], answer: { status: 200 } })
  })
})

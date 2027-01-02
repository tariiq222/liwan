import { actorLabelFor } from './helpers.js'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { vendorActorIssuer } from '../../admin-auth/grants.js'
import { migrate } from '../../db.js'
import { url } from '../../__tests__/commercial-helpers.js'
import { sharedTenantWithBinding, stuckBackupJob } from '../../__tests__/helpers/stuck-shared-job.js'
import { vendorAccount } from '../../__tests__/helpers/vendor-session.js'
import { askAs, auditRows, grantedActor, insertLegacyOperation, insertSharedJob } from '../read/__tests__/workspace-fixtures.js'

const reason = 'Checked the failure on the host'
const TABLES = { recover: 'shared_job_recoveries', abandon: 'shared_job_abandonments' } as const
const UNSUPPORTED = { recover: 'shared_job_not_recoverable', abandon: 'shared_job_not_abandonable' } as const
type Action = keyof typeof TABLES

describe.skipIf(!url)('platform operation actions (live PostgreSQL)', () => {
  const pool = new Pool({ connectionString: url, max: 6 })
  const vendorOperator = { issuer: vendorActorIssuer('platform-actions-test'), actorUid: 7 }
  beforeAll(async () => {
    await migrate(pool)
    await pool.query('TRUNCATE shared_job_abandonments, shared_job_recoveries, shared_job_events, shared_jobs, shared_registry_audit, shared_registry_hosts, shared_registry_bindings, shared_registry_state CASCADE')
    await pool.query('INSERT INTO shared_registry_state(singleton,revision) VALUES(true,0)')
    await vendorAccount(pool, ['sales_manager', 'operations'], 7)
  })
  beforeEach(() => { vi.stubEnv('LIWAN_TENANCY_MODE', 'shared') })
  afterEach(() => { vi.unstubAllEnvs() })
  afterAll(async () => { await pool.end() })

  const path = (id: string, action: Action) => `/v1/platform/operations/${id}/${action}`
  const inputFor = (id: string, action: Action) => action === 'abandon' ? { reason, confirm_operation_id: id } : { reason }
  const ask = (actor: number, id: string, action: Action, input: Record<string, unknown> = inputFor(id, action)) => askAs(pool, actor, path(id, action), input)
  const refusal = (status: number, code: string, field?: string) => ({ status, data: { code, message: code, ...(field ? { field } : {}) } })
  const requests = async (id: string, action: Action) => (await pool.query(`SELECT issuer,actor_uid::int AS uid,reason,state FROM ${TABLES[action]} WHERE job_id=$1`, [id])).rows
  async function stuck() {
    const tenant = await sharedTenantWithBinding(pool, vendorOperator, 'platops')
    return { tenant, id: await stuckBackupJob(pool, tenant, vendorOperator) }
  }

  describe.each(['recover', 'abandon'] as const)('%s', action => {
    it('records the request once as the Liwan user: 202, then 200 for the one already waiting', async () => {
      const { id } = await stuck()
      const actor = await grantedActor(pool, 'operations.manage')
      expect(await ask(actor, id, action)).toEqual({ status: 202, data: { operation_id: id, state: 'pending', replay: false } })
      expect(await ask(actor, id, action)).toEqual({ status: 200, data: { operation_id: id, state: 'pending', replay: true } })
      expect(await requests(id, action)).toEqual([{ issuer: (await actorLabelFor(pool, actor, 'operations.manage')), uid: actor, reason, state: 'pending' }])
      const verb = action === 'recover' ? 'recovery' : 'abandon'
      expect((await pool.query('SELECT actor,reason FROM audit_events WHERE subject=$1 AND action=$2', [id, `shared_job.${verb}_requested`])).rows).toEqual([{ actor: (await actorLabelFor(pool, actor, 'operations.manage', true)), reason }])
      const row = { capability: 'operations.manage', method: 'POST', route: `operations.${action}`, target: id, code: null }
      expect(await auditRows(pool, actor)).toEqual([
        { ...row, result: 'authorized', status: null }, { ...row, result: 'succeeded', status: 202 }, { ...row, result: 'authorized', status: null }, { ...row, result: 'succeeded', status: 200 },
      ])
    })

    it('is refused without operations.manage, with an audit row and nothing stored', async () => {
      const { id } = await stuck()
      const actor = await grantedActor(pool, 'workspaces.suspend')
      expect(await ask(actor, id, action)).toEqual({ status: 403, data: { code: 'forbidden', message: 'Forbidden' } })
      expect(await auditRows(pool, actor)).toEqual([{ capability: 'operations.manage', method: 'POST', route: `operations.${action}`, target: id, result: 'refused', status: 403, code: 'forbidden' }])
      expect(await requests(id, action)).toEqual([])
    })

    it('answers 404 for an unknown id and 409 for a legacy operation, a job that is not stuck and an operation it does not cover', async () => {
      const { tenant } = await stuck()
      const actor = await grantedActor(pool, 'operations.manage')
      expect(await ask(actor, randomUUID(), action)).toEqual(refusal(404, 'not_found'))
      const verified = await insertSharedJob(pool, { tenant, state: 'verified', secret: 'none' })
      const uncovered = await insertSharedJob(pool, { tenant, operation: 'reconfigure', state: 'needs_intervention', secret: 'none' })
      for (const id of [await insertLegacyOperation(pool, { tenant, status: 'failed' }), verified, uncovered]) {
        expect(await ask(actor, id, action)).toEqual(refusal(409, UNSUPPORTED[action]))
        expect(await requests(id, action)).toEqual([])
      }
    })

    it('answers 409 when the workspace has its operations disabled, and 409 outside shared tenancy, with nothing stored', async () => {
      const { tenant, id } = await stuck()
      const actor = await grantedActor(pool, 'operations.manage')
      vi.stubEnv('LIWAN_TENANCY_MODE', 'dedicated')
      expect(await ask(actor, id, action)).toEqual(refusal(409, 'shared_execution_unavailable'))
      vi.stubEnv('LIWAN_TENANCY_MODE', 'shared')
      await pool.query('UPDATE tenants SET operations_enabled=false WHERE id=$1', [tenant])
      expect(await ask(actor, id, action)).toEqual(refusal(409, 'tenant_operations_unavailable'))
      expect(await requests(id, action)).toEqual([])
    })

    it('answers 403 when the grant is revoked after the gate let the call in', async () => {
      const { id } = await stuck()
      const actor = await grantedActor(pool, 'operations.manage')
      // The gate's own read is over once the `authorized` row is written.
      const late = new Proxy(pool, { get(target, property) {
        if (property === 'query') return async (text: string, values?: unknown[]) => {
          const result = await target.query(text, values)
          if (text.includes('INSERT INTO platform_audit_events')) await target.query("UPDATE platform_actors SET revoked_at=now(),revoked_by='test',revoke_reason='Revoked in flight' WHERE user_id=$1 AND revoked_at IS NULL", [actor])
          return result
        }
        const value = Reflect.get(target, property)
        return typeof value === 'function' ? value.bind(target) : value
      } })
      expect(await askAs(late, actor, path(id, action), inputFor(id, action))).toEqual(refusal(403, 'shared_job_forbidden'))
      expect(await requests(id, action)).toEqual([])
    })
  })

  it('answers 409 for the recovery of a job whose failed setup was already cleaned, and keeps that outcome', async () => {
    const { id } = await stuck()
    await pool.query("INSERT INTO shared_job_recoveries(job_id,issuer,actor_uid,reason,state,completed_at,clean_up_attempt_id) SELECT id,'operator',0,$2,'cleaned',now(),attempt_id FROM shared_jobs WHERE id=$1", [id, reason])
    expect(await ask(await grantedActor(pool, 'operations.manage'), id, 'recover')).toEqual(refusal(409, 'shared_job_cleaned'))
    expect(await requests(id, 'recover')).toEqual([{ issuer: 'operator', uid: 0, reason, state: 'cleaned' }])
  })

  it('refuses an abandonment whose confirmation names another operation or none, before any lookup', async () => {
    const { id } = await stuck()
    const actor = await grantedActor(pool, 'operations.manage')
    expect(await ask(actor, id, 'abandon', { reason, confirm_operation_id: randomUUID() })).toEqual(refusal(422, 'confirmation_mismatch', 'confirm_operation_id'))
    expect(await ask(actor, randomUUID(), 'abandon', { reason, confirm_operation_id: id })).toMatchObject({ status: 422, data: { code: 'confirmation_mismatch' } })
    expect(await ask(actor, id, 'abandon', { reason })).toMatchObject({ status: 422, data: { code: 'invalid', field: 'confirm_operation_id' } })
    expect(await requests(id, 'abandon')).toEqual([])
  })
})

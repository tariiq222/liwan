import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate } from '../db.js'
import { url } from './commercial-helpers.js'

/** Audit, operation and payment events are appended and never removed; only the two documented updates pass. */
const suite = url ? describe : describe.skip
suite('append-only audit, operation and payment events', () => {
  const pool = new Pool({ connectionString: url })
  const clear = () => pool.query('TRUNCATE audit_events, payment_events, tenants CASCADE')
  beforeAll(async () => { await migrate(pool); await clear() })
  afterAll(async () => { await clear(); await pool.end() })

  describe('operation_events', () => {
    async function event() {
      const tenant = randomUUID(), operation = randomUUID()
      await pool.query("INSERT INTO tenants(id,name,commercial_mode,hosting_model,inventory_target,operations_enabled) VALUES($1,'Append only','saas','dedicated_managed',$2,false)", [tenant, `append-only-${tenant}`])
      await pool.query("INSERT INTO operations(id,tenant_id,actor_uid,issuer,type,request_id,reason,payload,payload_digest) VALUES($1,$2,'7','append-only','backup',$3,'Append only fixture','{}','fixture')", [operation, tenant, randomUUID()])
      return (await pool.query("INSERT INTO operation_events(operation_id,stage,status) VALUES($1,'queued','queued') RETURNING id", [operation])).rows[0].id as string
    }
    it('refuses every update and delete', async () => {
      const id = await event()
      await expect(pool.query("UPDATE operation_events SET status='succeeded' WHERE id=$1", [id])).rejects.toThrow('operation_events_immutable')
      await expect(pool.query("UPDATE operation_events SET at=now() - interval '1 day' WHERE id=$1", [id])).rejects.toThrow('operation_events_immutable')
      await expect(pool.query('DELETE FROM operation_events WHERE id=$1', [id])).rejects.toThrow('operation_events_immutable')
      expect((await pool.query('SELECT stage,status FROM operation_events WHERE id=$1', [id])).rows).toEqual([{ stage: 'queued', status: 'queued' }])
    })
  })

  describe('audit_events', () => {
    async function event(customer: string) {
      const id = randomUUID()
      await pool.query("INSERT INTO audit_events(id,actor,action,subject,reason,metadata) VALUES($1,'operator','append_only.test',$2,'fixture',$3)",
        [id, customer, JSON.stringify({ customer_id: customer, admin_login: 'owner@example.test', kept: 'yes' })])
      return id
    }
    it('refuses a delete and a change to any column other than metadata', async () => {
      const id = await event(randomUUID())
      await expect(pool.query('DELETE FROM audit_events WHERE id=$1', [id])).rejects.toThrow('audit_events_immutable')
      for (const change of ['id=gen_random_uuid()', "actor='someone else'", "action='other.action'", "subject='other subject'", "reason='rewritten'", "created_at=created_at - interval '1 day'"])
        await expect(pool.query(`UPDATE audit_events SET ${change} WHERE id=$1`, [id]), change).rejects.toThrow('audit_events_immutable')
      await expect(pool.query("UPDATE audit_events SET metadata='{}', actor='someone else' WHERE id=$1", [id])).rejects.toThrow('audit_events_immutable')
      expect((await pool.query('SELECT actor,action,reason FROM audit_events WHERE id=$1', [id])).rows).toEqual([{ actor: 'operator', action: 'append_only.test', reason: 'fixture' }])
    })
    it('lets the workspace deletion run strip personal keys from metadata', async () => {
      const customer = randomUUID(), id = await event(customer)
      // The statement of commercial/tenant-deletion-run.ts.
      const stripped = await pool.query(`UPDATE audit_events SET metadata = jsonb_strip_keys(metadata, $3::text[]) WHERE subject=ANY($1::text[]) OR metadata->>'customer_id'=$2`, [[customer], customer, ['admin_login']])
      expect(stripped.rowCount).toBe(1)
      expect((await pool.query('SELECT metadata FROM audit_events WHERE id=$1', [id])).rows[0].metadata).toEqual({ customer_id: customer, kept: 'yes' })
    })
  })

  describe('payment_events', () => {
    async function event(outcome: 'accepted' | 'rejected' = 'accepted') {
      const id = randomUUID()
      await pool.query(`INSERT INTO payment_events(id,provider,provider_event_id,status,amount_minor,currency,exponent,verified,confirmed,outcome,reason)
        VALUES($1,'simulator',$2,'succeeded',11500,'SAR',2,true,$3,$4,$5)`, [id, `evt-${id}`, outcome === 'accepted', outcome, outcome === 'accepted' ? null : 'event_mismatch'])
      return id
    }
    // The statement of commercial/payments.ts.
    const judge = (id: string, outcome: 'accepted' | 'rejected') => pool.query(`UPDATE payment_events SET outcome=$2,reason=$3,
      attempt_id=(SELECT id FROM payment_attempts WHERE provider=$4 AND provider_ref=$5) WHERE id=$1`, [id, outcome, outcome === 'rejected' ? 'attempt_mismatch' : null, 'simulator', `ref-${id}`])
    it('refuses a delete and a change to any column other than outcome, reason and attempt_id', async () => {
      const id = await event()
      await expect(pool.query('DELETE FROM payment_events WHERE id=$1', [id])).rejects.toThrow('payment_events_immutable')
      for (const change of ['id=gen_random_uuid()', "provider='moyasar'", "provider_event_id='other'", "status='failed'", 'amount_minor=1', "currency='USD'", 'exponent=3', 'verified=false', 'confirmed=false', "received_at=received_at - interval '1 day'"])
        await expect(pool.query(`UPDATE payment_events SET ${change} WHERE id=$1`, [id]), change).rejects.toThrow('payment_events_immutable')
      await expect(pool.query("UPDATE payment_events SET outcome='rejected', amount_minor=1 WHERE id=$1", [id])).rejects.toThrow('payment_events_immutable')
    })
    it('lets the settlement judge a recorded event', async () => {
      const accepted = await event(), rejected = await event()
      expect((await judge(accepted, 'accepted')).rowCount).toBe(1)
      expect((await judge(rejected, 'rejected')).rowCount).toBe(1)
      expect((await pool.query('SELECT outcome,reason FROM payment_events WHERE id=$1', [rejected])).rows).toEqual([{ outcome: 'rejected', reason: 'attempt_mismatch' }])
    })
    it('keeps a rejected event final', async () => {
      const mismatched = await event('rejected'), judged = await event()
      await judge(judged, 'rejected')
      for (const id of [mismatched, judged]) await expect(judge(id, 'accepted')).rejects.toThrow('payment_events_immutable')
    })
  })
})

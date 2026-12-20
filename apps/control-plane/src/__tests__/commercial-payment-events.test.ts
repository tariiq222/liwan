import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { randomUUID } from 'node:crypto'
import { Pool } from 'pg'
import { migrate, transaction } from '../db.js'
import { SimulatorAdapter } from '../commercial/payment-simulator.js'
import { PaymentError } from '../commercial/payment-adapter.js'
import { createPaymentAttempt, handleProviderEvent, reconcileUnknownAttempts, verifyReturnedAttempt } from '../commercial/payments.js'
import { recordFulfillmentFailure, processRefundOutbox } from '../commercial/settlements.js'
import { cancelOrder } from '../commercial/orders.js'
import { routesB } from '../commercial/routes-b.js'
import { fixedReturnOrigin } from '../commercial/return-origin.js'
import { monthly, seedAgreement, seedCharge } from './commercial-helpers.js'

const url = process.env.CONTROL_TEST_DATABASE_URL
if (url && new URL(url).pathname !== '/liwan_control_scratch_payfinal') throw new Error('payment tests require own scratch DB')
const suite = url ? describe : describe.skip
suite('simulated payment settlement on live PostgreSQL', () => {
  const pool = new Pool({connectionString:url,max:8})
  beforeAll(async () => { await migrate(pool) })
  beforeEach(async () => { await pool.query('TRUNCATE customers CASCADE'); await pool.query('TRUNCATE commercial_outbox') })
  afterAll(async () => { await pool.end() })
  async function fixture(adapter = new SimulatorAdapter()) {
    const customer_id=randomUUID(),sub=randomUUID(),revision=randomUUID(),order_id=randomUUID(),invoice=randomUUID()
    await transaction(pool, async c => {
      await c.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)',[customer_id,'Payment test','Manager','payments@example.test'])
      await c.query('INSERT INTO subscriptions(id,customer_id) VALUES($1,$2)',[sub,customer_id])
      await c.query('INSERT INTO subscription_revisions(id,subscription_id,revision,snapshot,charge_id,agreement_id) VALUES($1,$2,1,$3,$4,$5)',[revision,sub,{ cadence: monthly },await seedCharge(c, sub), await seedAgreement(c, sub)])
      await c.query(`INSERT INTO orders(id,customer_id,subscription_id,kind,charge_id,target_revision_id,payment_state,fulfillment_state,idempotency_key,request_digest,due_now_minor,currency,exponent)
        VALUES($1,$2,$3,'new',$4,$5,'awaiting_payment','not_started',$6,'fixture',11500,'SAR',2)`,[order_id,customer_id,sub,await seedCharge(c, sub),revision,randomUUID()])
      await c.query(`INSERT INTO invoices(id,customer_id,subscription_id,order_id,kind,currency,exponent,subtotal_minor,tax_minor,total_minor,period_start,period_end,due_at)
        VALUES($1,$2,$3,$4,'initial','SAR',2,10000,1500,11500,'2026-01-01','2026-02-01',now())`,[invoice,customer_id,sub,order_id])
    })
    const input = {order_id,customer_id,adapter,returnOrigin: fixedReturnOrigin('https://liwan.test')}
    return {input,adapter,order_id,invoice}
  }
  const deliver = (adapter: SimulatorAdapter, rawBody: Uint8Array) => handleProviderEvent(pool,{provider:'simulator',adapter,rawBody,headers:{}})
  async function state(order: string) { return (await pool.query('SELECT * FROM orders WHERE id=$1',[order])).rows[0] }
  async function counts(order: string) {
    return (await pool.query(`SELECT (SELECT count(*)::int FROM payment_attempts WHERE order_id=$1 AND status='succeeded') AS payments,
      (SELECT count(*)::int FROM commercial_outbox WHERE aggregate_id=$1::uuid::text AND kind='fulfillment.enqueue') AS outbox`,[order])).rows[0]
  }
  it('deduplicates sequential succeeded callbacks and uses issued invoice money',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    expect(a.amount.minor).toBe(11500)
    f.adapter.settle(a.provider_ref)
    const [one,two]=f.adapter.duplicateBodies(a.provider_ref)
    expect(await deliver(f.adapter,one)).toEqual({status:200,outcome:'accepted'})
    expect(await deliver(f.adapter,two)).toEqual({status:200,outcome:'duplicate'})
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
    expect((await pool.query('SELECT status,paid_at FROM invoices WHERE id=$1',[f.invoice])).rows[0]).toMatchObject({status:'paid',paid_at:expect.any(Date)})
  })
  it('an event judged and bound to its attempt is final, and no event is ever removed',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref)
    expect(await deliver(f.adapter,f.adapter.duplicateBodies(a.provider_ref)[0])).toEqual({status:200,outcome:'accepted'})
    const event=(await pool.query('SELECT id,outcome FROM payment_events WHERE attempt_id=$1',[a.id])).rows[0]
    expect(event.outcome).toBe('accepted')
    await expect(pool.query("UPDATE payment_events SET outcome='rejected',reason='attempt_mismatch' WHERE id=$1",[event.id])).rejects.toThrow('payment_events_immutable')
    await expect(pool.query('UPDATE payment_events SET attempt_id=NULL WHERE id=$1',[event.id])).rejects.toThrow('payment_events_immutable')
    await expect(pool.query('DELETE FROM payment_events WHERE id=$1',[event.id])).rejects.toThrow('payment_events_immutable')
  })
  it('serializes concurrent duplicate callbacks and attempt creation',async () => {
    const f=await fixture(),create=vi.spyOn(f.adapter,'createAttempt')
    const attempts=await Promise.all([createPaymentAttempt(pool,f.input),createPaymentAttempt(pool,f.input)])
    expect(attempts[0].id).toBe(attempts[1].id);expect(create).toHaveBeenCalledTimes(1)
    const a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref)
    const body=f.adapter.webhookBody(a.provider_ref)
    const r=await Promise.all([deliver(f.adapter,body),deliver(f.adapter,body)])
    expect(r.map(x=>x.outcome).sort()).toEqual(['accepted','duplicate'])
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
  })
  it.each(['secret','merchant','amount'] as const)('rejects bad %s without settlement',async fault => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref)
    const overrides=fault==='amount'?{amount:{minor:1,currency:'SAR',exponent:2}}:fault==='merchant'?{merchant:'other'}:{secret:'wrong'}
    expect(await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref,overrides))).toEqual({status:fault==='amount'?200:401,outcome:'rejected'})
    expect((await state(f.order_id)).payment_state).toBe('awaiting_payment')
    expect(await counts(f.order_id)).toEqual({payments:0,outbox:0})
  })
  it('stale pending cannot regress paid',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref)
    const [paid,pending]=f.adapter.outOfOrderBodies(a.provider_ref)
    await deliver(f.adapter,paid);await deliver(f.adapter,pending)
    expect((await state(f.order_id)).payment_state).toBe('paid')
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
  })
  it('a return alone is not payment and the return origin must be a bare origin',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[a.id])
    expect(await verifyReturnedAttempt(pool,{attempt_id:a.id,customer_id:f.input.customer_id,adapter:f.adapter})).toEqual({order_id:f.order_id,payment_state:'awaiting_payment',fulfillment_state:'not_started',attempt_status:'redirected'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('redirected')
    await expect(createPaymentAttempt(pool,{...f.input,returnOrigin: fixedReturnOrigin('https://liwan.test/path')})).rejects.toMatchObject({status:422})
    expect((await pool.query('SELECT count(*)::int AS n FROM payment_attempts WHERE order_id=$1',[f.order_id])).rows[0].n).toBe(1)
  })
  it('hands the provider one return url per attempt that carries only the attempt id',async () => {
    const f=await fixture(),create=vi.spyOn(f.adapter,'createAttempt'),a=await createPaymentAttempt(pool,f.input)
    const expected=`https://liwan.test/api/commercial/payment-callback?attempt=${a.id}`
    expect(create.mock.calls[0]![0]).toMatchObject({attempt_id:a.id,success_url:expected,back_url:expected,callback_url:expected})
  })
  it('a return verifies only its own customer attempt, at most once per 5 seconds, and queues fulfillment once',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input),lookup=vi.spyOn(f.adapter,'lookupAttempt')
    const input={attempt_id:a.id,customer_id:f.input.customer_id,adapter:f.adapter}
    await expect(verifyReturnedAttempt(pool,{...input,customer_id:randomUUID()})).rejects.toMatchObject({status:404,code:'not_found'})
    await expect(verifyReturnedAttempt(pool,{...input,attempt_id:randomUUID()})).rejects.toMatchObject({status:404})
    await verifyReturnedAttempt(pool,input)
    expect(lookup).not.toHaveBeenCalled() // created moments ago: inside the throttle window
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[a.id])
    expect((await verifyReturnedAttempt(pool,input)).payment_state).toBe('awaiting_payment')
    expect(lookup).toHaveBeenCalledTimes(1)
    await verifyReturnedAttempt(pool,input);await verifyReturnedAttempt(pool,input)
    expect(lookup).toHaveBeenCalledTimes(1) // repeats within 5 seconds make no provider call
    f.adapter.settle(a.provider_ref)
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[a.id])
    const concurrent=await Promise.all([verifyReturnedAttempt(pool,input),verifyReturnedAttempt(pool,input)])
    expect(concurrent.map(r=>r.payment_state)).toContain('paid')
    expect(lookup).toHaveBeenCalledTimes(2) // one claim wins; the loser does not call the provider
    expect(await verifyReturnedAttempt(pool,input)).toEqual({order_id:f.order_id,payment_state:'paid',fulfillment_state:'queued',attempt_status:'succeeded'})
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[a.id])
    await verifyReturnedAttempt(pool,input)
    expect(lookup).toHaveBeenCalledTimes(2) // a settled attempt is never looked up again
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
  })
  it.each(['failed', 'canceled'] as const)('a return after a %s provider state reports that attempt_status while keeping the order awaiting_payment', async (outcome) => {
    const f = await fixture(), a = await createPaymentAttempt(pool, f.input)
    f.adapter.settle(a.provider_ref, outcome)
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1", [a.id])
    expect(await verifyReturnedAttempt(pool, { attempt_id: a.id, customer_id: f.input.customer_id, adapter: f.adapter })).toEqual({
      order_id: f.order_id, payment_state: 'awaiting_payment', fulfillment_state: 'not_started', attempt_status: outcome,
    })
  })
  it('a failing provider lookup on return is swallowed and leaves the attempt for the reconciler',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    vi.spyOn(f.adapter,'lookupAttempt').mockRejectedValue(new Error('provider down'))
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[a.id])
    expect(await verifyReturnedAttempt(pool,{attempt_id:a.id,customer_id:f.input.customer_id,adapter:f.adapter})).toMatchObject({payment_state:'awaiting_payment'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('redirected')
  })
  it('an expired or provider-cancelled attempt keeps the order payable and a new attempt on the same order is paid once',async () => {
    const f=await fixture(),first=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(first.provider_ref,'canceled')
    expect(await deliver(f.adapter,f.adapter.webhookBody(first.provider_ref))).toEqual({status:200,outcome:'accepted'})
    expect(await state(f.order_id)).toMatchObject({payment_state:'awaiting_payment',fulfillment_state:'not_started',cancelled:false})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[first.id])).rows[0].status).toBe('canceled')
    expect((await pool.query('SELECT status FROM invoices WHERE id=$1',[f.invoice])).rows[0].status).toBe('issued')
    const [a,b]=await Promise.all([createPaymentAttempt(pool,f.input),createPaymentAttempt(pool,f.input)])
    expect(a.id).toBe(b.id);expect(a.id).not.toBe(first.id)
    expect((await pool.query("SELECT count(*)::int AS n FROM payment_attempts WHERE order_id=$1 AND status IN ('created','redirected','pending','unknown')",[f.order_id])).rows[0].n).toBe(1)
    f.adapter.settle(a.provider_ref)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid',fulfillment_state:'queued'})
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
    await expect(createPaymentAttempt(pool,f.input)).rejects.toMatchObject({status:409,code:'payment_not_awaiting'})
    // The first attempt is closed at the provider: a replay of its cancel changes nothing.
    expect(await deliver(f.adapter,f.adapter.webhookBody(first.provider_ref))).toMatchObject({status:200})
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[first.id])).rows[0].status).toBe('canceled')
  })
  it('a live attempt older than the invoice lifetime is looked up first, so an expired one is replaced',async () => {
    const f=await fixture(),first=await createPaymentAttempt(pool,f.input)
    await pool.query("UPDATE payment_attempts SET created_at=now()-interval '31 minutes',updated_at=now()-interval '31 minutes' WHERE id=$1",[first.id])
    f.adapter.settle(first.provider_ref,'canceled') // expired at the provider; no webhook arrived
    const next=await createPaymentAttempt(pool,f.input)
    expect(next.id).not.toBe(first.id)
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[first.id])).rows[0].status).toBe('canceled')
    expect(await state(f.order_id)).toMatchObject({payment_state:'awaiting_payment'})
  })
  it('a stale attempt the provider still reports pending is returned, never duplicated',async () => {
    const f=await fixture(),first=await createPaymentAttempt(pool,f.input),create=vi.spyOn(f.adapter,'createAttempt')
    await pool.query("UPDATE payment_attempts SET created_at=now()-interval '31 minutes',updated_at=now()-interval '31 minutes' WHERE id=$1",[first.id])
    expect((await createPaymentAttempt(pool,f.input)).id).toBe(first.id)
    expect(create).not.toHaveBeenCalled()
  })
  it('throttles the stale lookup to one per 5 seconds and never turns a failing lookup into an error',async()=>{
    const f=await fixture(),first=await createPaymentAttempt(pool,f.input),lookup=vi.spyOn(f.adapter,'lookupAttempt')
    await pool.query("UPDATE payment_attempts SET created_at=now()-interval '31 minutes',updated_at=now()-interval '31 minutes' WHERE id=$1",[first.id])
    lookup.mockRejectedValueOnce(new Error('provider down'))
    expect((await createPaymentAttempt(pool,f.input)).id).toBe(first.id) // the failure is swallowed
    expect(lookup).toHaveBeenCalledTimes(1)
    expect((await createPaymentAttempt(pool,f.input)).id).toBe(first.id)
    expect(lookup).toHaveBeenCalledTimes(1) // claimed within the last 5 seconds: no second provider call
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[first.id])
    await createPaymentAttempt(pool,f.input)
    expect(lookup).toHaveBeenCalledTimes(2)
  })
  it('records a late success of a cancelled attempt after another attempt paid as a duplicate charge, not silently',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref,'canceled');await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    const b=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(b.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(b.provider_ref))
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid'})
    f.adapter.settle(a.provider_ref) // the first invoice was in fact paid after all
    expect(await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))).toEqual({status:200,outcome:'accepted'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('succeeded')
    expect(await counts(f.order_id)).toEqual({payments:2,outbox:1}) // one fulfillment, two charges
    const audit=(await pool.query("SELECT metadata FROM audit_events WHERE action='payment.duplicate_charge' AND subject=$1",[f.order_id])).rows
    expect(audit).toHaveLength(1);expect(audit[0].metadata).toMatchObject({attempt_id:a.id})
    expect((await pool.query("SELECT payload FROM commercial_outbox WHERE kind='reconcile.refund' AND aggregate_id=$1",[f.order_id])).rows[0].payload).toMatchObject({duplicate:true,attempt_id:a.id})
    const refund=vi.spyOn(f.adapter,'refund')
    expect(await processRefundOutbox(pool,f.adapter)).toBe(1)
    const notes=(await pool.query('SELECT kind,status,amount_minor,reason FROM invoice_adjustments WHERE invoice_id=$1',[f.invoice])).rows
    expect(notes).toEqual([{kind:'credit_note',status:'pending',amount_minor:'11500',reason:`duplicate payment — manual review (attempt ${a.id})`}])
    expect(refund).not.toHaveBeenCalled()
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid',fulfillment_state:'queued'})
    // A redelivery of the same duplicate adds nothing.
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref));await processRefundOutbox(pool,f.adapter)
    expect((await pool.query('SELECT count(*)::int AS n FROM invoice_adjustments WHERE invoice_id=$1',[f.invoice])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='payment.duplicate_charge' AND subject=$1",[f.order_id])).rows[0].n).toBe(1)
  })
  it('a refunded duplicate charge is recorded on its attempt and leaves the paid order alone',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    await pool.query("UPDATE payment_attempts SET status='canceled' WHERE id=$1",[a.id])
    const b=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(b.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(b.provider_ref)) // B pays the order
    f.adapter.settle(a.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref)) // A is a duplicate
    expect((await state(f.order_id)).paid_attempt_id).toBe(b.id)
    await processRefundOutbox(pool,f.adapter)
    const duplicate=await f.adapter.lookupAttempt(a.provider_ref)
    await f.adapter.refund(duplicate.payment_id!) // the operator refunds the duplicate at the provider
    expect(await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))).toEqual({status:200,outcome:'accepted'})
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid',fulfillment_state:'queued',paid_attempt_id:b.id})
    expect(await counts(f.order_id)).toEqual({payments:2,outbox:1})
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='payment.duplicate_refunded' AND subject=$1",[f.order_id])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM commercial_outbox WHERE aggregate_id=$1 AND kind='payment.intervention'",[f.order_id])).rows[0].n).toBe(0)
    // The credit note stays pending until the operator records the provider reference.
    expect((await pool.query('SELECT status FROM invoice_adjustments WHERE invoice_id=$1',[f.invoice])).rows).toEqual([{status:'pending'}])
  })
  it('refunding the attempt that paid the order still refunds the order',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect((await state(f.order_id)).paid_attempt_id).toBe(a.id)
    await f.adapter.refund((await f.adapter.lookupAttempt(a.provider_ref)).payment_id!)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect(await state(f.order_id)).toMatchObject({payment_state:'refunded',paid_attempt_id:a.id})
  })
  it('the reconciler cancels a payable attempt of an order another attempt already paid',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    const bid=randomUUID(),created=await f.adapter.createAttempt({attempt_id:bid,order_id:f.order_id,amount:{minor:11500,currency:'SAR',exponent:2},description:'x',success_url:'https://liwan.test/a',back_url:'https://liwan.test/a',callback_url:'https://liwan.test/a'})
    const b=(await pool.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,merchant_ref,provider_ref,amount_minor,currency,exponent,status,kind)
      SELECT $1,order_id,invoice_id,provider,mode,merchant_ref,$2,amount_minor,currency,exponent,'redirected',kind FROM payment_attempts WHERE id=$3 RETURNING id`,[bid,created.provider_ref,a.id])).rows[0]
    await reconcileUnknownAttempts(pool,f.adapter)
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[b.id])).rows[0].status).toBe('canceled')
    expect((await f.adapter.lookupAttempt(created.provider_ref)).status).toBe('canceled')
  })
  it('closes a token charge the provider does not know so the renewal can be paid by hand',async()=>{
    const f=await fixture(),order=await state(f.order_id)
    const insert=(ref:string,id=randomUUID())=>pool.query(`INSERT INTO payment_attempts(id,order_id,invoice_id,provider,mode,merchant_ref,provider_ref,amount_minor,currency,exponent,status,kind)
      SELECT $1,$2,$3,'simulator','simulator',$2::uuid::text,$4,11500,'SAR',2,'unknown','saved_card'`,[id,f.order_id,f.invoice,ref])
    // A payment id the provider answered 404 for is authoritative.
    await insert(`pay_gone_${randomUUID()}`)
    const next=await createPaymentAttempt(pool,f.input)
    expect(next.status).toBe('redirected')
    expect((await pool.query("SELECT status FROM payment_attempts WHERE order_id=$1 AND kind='saved_card'",[f.order_id])).rows).toEqual([{status:'failed'}])
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE action='payment.direct_payment_missing' AND subject=$1",[f.order_id])).rows[0].n).toBe(1)
    expect(await state(f.order_id)).toMatchObject({payment_state:'awaiting_payment'})
    // Only our own attempt id as the reference (the idempotency key before the answer arrived) proves nothing yet: it waits out a grace period.
    await pool.query("UPDATE payment_attempts SET status='canceled' WHERE order_id=$1 AND kind<>'saved_card'",[f.order_id])
    await pool.query('DELETE FROM payment_attempts WHERE order_id=$1 AND kind=\'saved_card\'',[f.order_id])
    const own=randomUUID()
    await insert(own,own)
    await expect(createPaymentAttempt(pool,f.input)).rejects.toBeTruthy()
    expect((await pool.query("SELECT status FROM payment_attempts WHERE order_id=$1 AND kind='saved_card'",[f.order_id])).rows).toEqual([{status:'unknown'}])
    await pool.query("UPDATE payment_attempts SET created_at=now()-interval '2 hours' WHERE order_id=$1 AND kind='saved_card'",[f.order_id])
    expect((await createPaymentAttempt(pool,f.input)).status).toBe('redirected')
    expect((await pool.query("SELECT status FROM payment_attempts WHERE order_id=$1 AND kind='saved_card'",[f.order_id])).rows).toEqual([{status:'failed'}])
  })
  it('never closes a hosted invoice attempt because the provider says it is missing',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    await pool.query("UPDATE payment_attempts SET status='unknown' WHERE id=$1",[a.id])
    vi.spyOn(f.adapter,'lookupAttempt').mockRejectedValue(new PaymentError('not_found','inv'))
    await expect(createPaymentAttempt(pool,f.input)).rejects.toBeTruthy()
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('unknown')
  })
  it('cancels the live attempt at the provider when an earlier cancelled attempt turns out to be paid',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    await pool.query("UPDATE payment_attempts SET status='canceled' WHERE id=$1",[a.id]) // closed locally, still payable at the provider
    const b=await createPaymentAttempt(pool,f.input)
    expect(b.id).not.toBe(a.id)
    f.adapter.settle(a.provider_ref)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[b.id])).rows[0].status).toBe('canceled')
    expect((await f.adapter.lookupAttempt(b.provider_ref)).status).toBe('canceled')
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
  })
  it('leaves a sibling the provider could not cancel live for the reconciler',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    await pool.query("UPDATE payment_attempts SET status='canceled' WHERE id=$1",[a.id])
    const b=await createPaymentAttempt(pool,f.input)
    vi.spyOn(f.adapter,'cancelAttempt').mockRejectedValue(new Error('provider down'))
    f.adapter.settle(a.provider_ref)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[b.id])).rows[0].status).toBe('redirected')
  })
  it('a stale attempt that was in fact paid settles the order instead of starting a second charge',async () => {
    const f=await fixture(),first=await createPaymentAttempt(pool,f.input),create=vi.spyOn(f.adapter,'createAttempt')
    await pool.query("UPDATE payment_attempts SET created_at=now()-interval '31 minutes',updated_at=now()-interval '31 minutes' WHERE id=$1",[first.id])
    f.adapter.settle(first.provider_ref)
    await expect(createPaymentAttempt(pool,f.input)).rejects.toMatchObject({status:409,code:'payment_not_awaiting'})
    expect(create).not.toHaveBeenCalled()
    expect(await state(f.order_id)).toMatchObject({payment_state:'paid'})
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
  })
  it('a declined attempt closes it and leaves the order payable: a new attempt opens, and a late success of the first is still honoured',async () => {
    const f=await fixture(),first=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(first.provider_ref,'failed')
    expect(await deliver(f.adapter,f.adapter.webhookBody(first.provider_ref))).toEqual({status:200,outcome:'accepted'})
    expect(await state(f.order_id)).toMatchObject({payment_state:'awaiting_payment'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[first.id])).rows[0].status).toBe('failed')
    const second=await createPaymentAttempt(pool,f.input)
    expect(second.id).not.toBe(first.id)
    // A repeated decline event changes nothing.
    expect(await deliver(f.adapter,f.adapter.webhookBody(first.provider_ref))).toEqual({status:200,outcome:'duplicate'})
  })
  it('paid after cancellation requires refund rather than fulfillment',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    await pool.query('UPDATE orders SET cancelled=true WHERE id=$1',[f.order_id]);f.adapter.settle(a.provider_ref)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect((await state(f.order_id)).payment_state).toBe('refund_pending')
    expect((await pool.query('SELECT kind FROM commercial_outbox WHERE aggregate_id=$1',[f.order_id])).rows).toEqual([{kind:'reconcile.refund'}])
  })
  it('cancels an awaiting order, releases its target, and records provider cancellation', async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const order=await state(f.order_id)
    await pool.query('UPDATE subscriptions SET target_revision_id=$2,revision=revision+1 WHERE id=$1',[order.subscription_id,order.target_revision_id])
    const principal:any={actor_id:'7',kind:'customer',customer_id:f.input.customer_id,tenant_id:null,capabilities:['subscription.manage']}
    const cancel=vi.spyOn(f.adapter,'cancelAttempt')
    await expect(cancelOrder(pool,{order_id:f.order_id,principal:{...principal,customer_id:randomUUID()},reason:'Cancel purchase',adapter:f.adapter})).rejects.toMatchObject({status:404})
    const pathname=`/v1/commercial/orders/${f.order_id}/cancel`
    expect(await routesB(pool,{method:'POST',pathname,raw:JSON.stringify({reason:'Cancel purchase'}),issuer:'vendor-test',actor:7,capabilities:['vendor.subscriptions.manage'],stepUpFresh:true},new URL(pathname,'https://liwan.test'),{adapter:f.adapter,returnOrigin: fixedReturnOrigin('https://liwan.test')})).toMatchObject({status:200,data:{id:f.order_id}})
    expect(cancel).toHaveBeenCalledWith(a.provider_ref)
    expect(await state(f.order_id)).toMatchObject({cancelled:true,fulfillment_state:'not_started'})
    expect((await pool.query('SELECT target_revision_id,revision FROM subscriptions WHERE id=$1',[order.subscription_id])).rows[0]).toEqual({target_revision_id:null,revision:2})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('canceled')
    expect((await pool.query('SELECT status FROM invoices WHERE id=$1',[f.invoice])).rows[0].status).toBe('void')
    f.adapter.settle(a.provider_ref)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect((await state(f.order_id)).payment_state).toBe('refund_pending')
    const refund=vi.spyOn(f.adapter,'refund')
    await Promise.all([processRefundOutbox(pool,f.adapter),processRefundOutbox(pool,f.adapter)])
    await processRefundOutbox(pool,f.adapter)
    expect(refund).not.toHaveBeenCalled()
    expect((await pool.query('SELECT status FROM invoices WHERE id=$1',[f.invoice])).rows[0].status).toBe('void')
    expect((await pool.query('SELECT kind,status FROM invoice_adjustments WHERE invoice_id=$1',[f.invoice])).rows).toEqual([{kind:'credit_note',status:'pending'}])
    expect((await pool.query("SELECT status FROM commercial_outbox WHERE aggregate_id=$1 AND kind='reconcile.refund'",[f.order_id])).rows).toEqual([{status:'done'}])
  })
  it('a crash after the provider cancel leaves unknown, the reconciler settles it, and the retried cancel succeeds',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const principal:any={actor_id:'7',kind:'vendor',customer_id:null,tenant_id:null,capabilities:['vendor.subscriptions.manage']}
    let connections=0
    // The settle transaction is the second one cancelOrder opens: it never starts, as in a process crash.
    const crashing={connect:()=>{if(++connections===2)throw new Error('process crashed');return pool.connect()},query:pool.query.bind(pool)} as unknown as Pool
    const cancel=vi.spyOn(f.adapter,'cancelAttempt')
    await expect(cancelOrder(crashing,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).rejects.toThrow('process crashed')
    expect(cancel).toHaveBeenCalledWith(a.provider_ref)
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('unknown')
    expect(await state(f.order_id)).toMatchObject({cancelled:false,payment_state:'awaiting_payment'})
    // While the outcome is unknown a second cancel is refused rather than guessed.
    await expect(cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).rejects.toMatchObject({status:409,code:'payment_reconciliation_required'})
    expect(await reconcileUnknownAttempts(pool,f.adapter)).toEqual([{id:a.id,outcome:'accepted'}])
    expect(await state(f.order_id)).toMatchObject({cancelled:false,payment_state:'awaiting_payment'})
    expect(await cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).toMatchObject({id:f.order_id})
    expect(await state(f.order_id)).toMatchObject({cancelled:true})
    expect((await pool.query('SELECT status FROM invoices WHERE id=$1',[f.invoice])).rows[0].status).toBe('void')
  })
  it('a provider cancel that failed while the invoice is still payable gives the attempt back so a retry can cancel',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const principal:any={actor_id:'7',kind:'vendor',customer_id:null,tenant_id:null,capabilities:['vendor.subscriptions.manage']}
    const cancel=vi.spyOn(f.adapter,'cancelAttempt').mockRejectedValueOnce(new Error('timeout before reaching the provider'))
    await expect(cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).rejects.toMatchObject({status:409,code:'payment_reconciliation_required'})
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('redirected')
    expect(await cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).toMatchObject({id:f.order_id})
    expect(cancel).toHaveBeenCalledTimes(2)
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('canceled')
  })
  it('a cancel that crashed before reaching the provider is given back by the reconciler and can be cancelled again',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const principal:any={actor_id:'7',kind:'vendor',customer_id:null,tenant_id:null,capabilities:['vendor.subscriptions.manage']}
    // Step 1 committed the reservation; the process died before cancelAttempt: the provider never heard of it.
    await pool.query("UPDATE payment_attempts SET status='unknown',updated_at=now() WHERE id=$1",[a.id])
    const cancel=vi.spyOn(f.adapter,'cancelAttempt')
    await expect(cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).rejects.toMatchObject({status:409,code:'payment_reconciliation_required'})
    expect(cancel).not.toHaveBeenCalled()
    expect((await reconcileUnknownAttempts(pool,f.adapter)).map(r=>r.id)).toEqual([a.id]) // the provider answers pending
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('pending')
    expect(await cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).toMatchObject({id:f.order_id})
    expect(cancel).toHaveBeenCalledWith(a.provider_ref)
    expect((await pool.query('SELECT status FROM payment_attempts WHERE id=$1',[a.id])).rows[0].status).toBe('canceled')
  })
  it('refuses to cancel an order whose payment succeeded while the provider was being called',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const principal:any={actor_id:'7',kind:'vendor',customer_id:null,tenant_id:null,capabilities:['vendor.subscriptions.manage']}
    f.adapter.settle(a.provider_ref,'succeeded')
    vi.spyOn(f.adapter,'cancelAttempt').mockRejectedValue(new Error('invoice already paid'))
    await expect(cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).rejects.toMatchObject({status:409,code:'order_not_cancellable'})
    expect(await state(f.order_id)).toMatchObject({cancelled:false,payment_state:'paid'})
    expect(await counts(f.order_id)).toEqual({payments:1,outbox:1})
  })
  it.each(['paid','queued','applying'] as const)('refuses cancellation after %s', async stage => {
    const f=await fixture()
    await pool.query('UPDATE orders SET payment_state=$2,fulfillment_state=$3 WHERE id=$1',[f.order_id,stage==='paid'?'paid':'awaiting_payment',stage==='paid'?'not_started':stage])
    const principal:any={actor_id:'7',kind:'vendor',customer_id:null,tenant_id:null,capabilities:['vendor.subscriptions.manage']}
    await expect(cancelOrder(pool,{order_id:f.order_id,principal,reason:'Cancel purchase',adapter:f.adapter})).rejects.toMatchObject({status:409})
  })
  it('refunded after applied preserves entitlement and emits manual intervention audit/outbox',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const paid=f.adapter.settle(a.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    const order=await state(f.order_id)
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1",[f.order_id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=$2,state='active',revision=revision+1 WHERE id=$1",[order.subscription_id,order.target_revision_id])
    await f.adapter.refund(paid.payment_id!)
    await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    expect(await state(f.order_id)).toMatchObject({payment_state:'refunded',fulfillment_state:'applied'})
    expect((await pool.query('SELECT applied_revision_id FROM subscriptions WHERE id=$1',[order.subscription_id])).rows[0].applied_revision_id).toBe(order.target_revision_id)
    expect((await pool.query("SELECT count(*)::int AS n FROM commercial_outbox WHERE aggregate_id=$1 AND kind='payment.intervention'",[f.order_id])).rows[0].n).toBe(1)
    expect((await pool.query("SELECT count(*)::int AS n FROM audit_events WHERE subject=$1 AND action='payment.intervention'",[f.order_id])).rows[0].n).toBe(1)
    const notices=(await pool.query("SELECT payload FROM commercial_outbox WHERE kind='billing.notice' AND aggregate_id=$1 AND payload->>'type'='payment_refunded'",[order.subscription_id])).rows
    expect(notices).toHaveLength(1)
    expect(notices[0].payload).toMatchObject({type:'payment_refunded',subscription_id:order.subscription_id,amount:{currency:'SAR',exponent:2}})
    expect(notices[0].payload.trial_reverted).toBeUndefined()
  })
  it('credits each partial provider refund after fulfillment by its own part, once per event',async()=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const paid=f.adapter.settle(a.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    const order=await state(f.order_id)
    await pool.query("UPDATE orders SET fulfillment_state='applied' WHERE id=$1",[f.order_id])
    await pool.query("UPDATE subscriptions SET applied_revision_id=$2,state='active',revision=revision+1 WHERE id=$1",[order.subscription_id,order.target_revision_id])
    const money=(minor:number)=>({currency:'SAR',exponent:2,minor})
    await f.adapter.refund(paid.payment_id!,money(3000))
    const first=f.adapter.webhookBody(a.provider_ref,{eventId:'evt-partial-1'})
    expect(await deliver(f.adapter,first)).toEqual({status:200,outcome:'accepted'})
    expect(await deliver(f.adapter,first)).toEqual({status:200,outcome:'duplicate'})
    await f.adapter.refund(paid.payment_id!,money(2000))
    expect(await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref,{eventId:'evt-partial-2'}))).toEqual({status:200,outcome:'accepted'})
    // The same cumulative state seen again under a new event id adds nothing.
    expect(await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref,{eventId:'evt-partial-2-again'}))).toEqual({status:200,outcome:'accepted'})
    expect((await pool.query("SELECT count(*)::int AS n FROM commercial_outbox WHERE aggregate_id=$1 AND kind='payment.intervention'",[f.order_id])).rows[0].n).toBe(2)
    // One notice per cumulative refunded figure, naming that figure.
    expect((await pool.query("SELECT payload->'amount'->>'minor' AS minor FROM commercial_outbox WHERE kind='billing.notice' AND aggregate_id=$1 AND payload->>'type'='payment_refunded' ORDER BY minor",[order.subscription_id])).rows)
      .toEqual([{minor:'3000'},{minor:'5000'}])
    await processRefundOutbox(pool,f.adapter)
    expect((await pool.query("SELECT amount_minor::int AS minor,status FROM invoice_adjustments WHERE invoice_id=$1 ORDER BY amount_minor",[f.invoice])).rows).toEqual([{minor:2000,status:'pending'},{minor:3000,status:'pending'}])
    expect(await state(f.order_id)).toMatchObject({payment_state:'refunded',fulfillment_state:'applied'})
    await expect(f.adapter.refund(paid.payment_id!,money(7000))).rejects.toMatchObject({code:'invalid_amount'})
  })
  it.each(['merchant','mode'] as const)('rejects wrong %s returned by authoritative lookup',async fault=>{
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    const event=f.adapter.settle(a.provider_ref)
    vi.spyOn(f.adapter,'lookupAttempt').mockResolvedValue({...event,...(fault==='merchant'?{merchant_account:'other'}:{live:true})})
    expect(await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))).toEqual({status:200,outcome:'rejected'})
    await pool.query("UPDATE payment_attempts SET updated_at=now()-interval '10 seconds' WHERE id=$1",[a.id])
    await verifyReturnedAttempt(pool,{attempt_id:a.id,customer_id:f.input.customer_id,adapter:f.adapter})
    expect((await state(f.order_id)).payment_state).toBe('awaiting_payment')
  })
  it('unknown creation looks up before another attempt and can reconcile later',async () => {
    const adapter=new SimulatorAdapter({defaultOutcome:'timeout'}),f=await fixture(adapter)
    await expect(createPaymentAttempt(pool,f.input)).rejects.toMatchObject({status:503})
    const lookup=vi.spyOn(adapter,'lookupByAttemptId'),create=vi.spyOn(adapter,'createAttempt')
    const a=await createPaymentAttempt(pool,f.input)
    expect(lookup).toHaveBeenCalledTimes(1);expect(create).not.toHaveBeenCalled()
    const event=await adapter.lookupAttempt(a.provider_ref)
    const body=adapter.webhookBody(a.provider_ref,{status:'succeeded',eventId:randomUUID()})
    // Authoritative simulated provider is still pending, so callback alone cannot pay.
    expect(event.status).toBe('pending');await deliver(adapter,body)
    expect((await state(f.order_id)).payment_state).toBe('awaiting_payment')
    expect(await reconcileUnknownAttempts(pool,adapter)).toContainEqual({id:a.id,outcome:'ignored'})
  })
  it('failed fulfillment records a pending credit once, never deletes invoice',async () => {
    const f=await fixture(),a=await createPaymentAttempt(pool,f.input)
    f.adapter.settle(a.provider_ref);await deliver(f.adapter,f.adapter.webhookBody(a.provider_ref))
    await transaction(pool,async c=>{
      expect(await recordFulfillmentFailure(c,{order_id:f.order_id,reason:'Fulfillment failed',actor:'test'})).toHaveLength(1)
      expect(await recordFulfillmentFailure(c,{order_id:f.order_id,reason:'Fulfillment retry failed',actor:'test'})).toHaveLength(0)
    })
    expect((await pool.query('SELECT status FROM invoices WHERE id=$1',[f.invoice])).rows[0].status).toBe('credit_pending')
    expect((await pool.query('SELECT kind,status,amount_minor FROM invoice_adjustments WHERE invoice_id=$1',[f.invoice])).rows).toEqual([{kind:'credit_note',status:'pending',amount_minor:'11500'}])
  })
})

import { randomUUID } from 'node:crypto'
import { z } from 'zod'
import { actorName } from '../admin-auth/accounts.js'
import type { Pool } from 'pg'
import type { IncomingHttpHeaders } from 'node:http'
import { quoteRequestSchema, acceptQuoteRequestSchema, customerTermsRevisionSchema, invoiceExportSchema, invoiceStatusSchema, recordReturnedRefundRequestSchema, refundCreditNoteRequestSchema, releaseRefundHoldRequestSchema, voidRenewalInvoiceRequestSchema, tenantDeletionStateSchema, type Principal } from '@liwan/commercial-contracts'
import { parseBody, need, needGrant, type CommercialInput } from './http.js'
import { CommercialHttpError } from './lifecycle.js'
import { appliedTermsOf, createCustomerTerms } from './customer-terms.js'
import { buildQuote, createQuoteForCustomer } from './quotes.js'
import { transaction } from '../db.js'
import { getSubscription } from './subscriptions.js'
import { cancelOrder, cancelOrderBodySchema } from './orders.js'
import { acceptQuote } from './quote-orders.js'
import { createCustomer, listCustomers, customerView, parseCustomerCreate } from './customers.js'
import { approveAgreement, createDraft, editDraft, getAgreement, issueAgreement, listAgreements, withdrawIssued } from './agreements.js'
import { listGuidePrices, putGuidePrices } from './guide-prices.js'
import { attention } from './attention.js'
import { listClients } from './clients.js'
import { listVendorInvoices, getVendorInvoice, getCustomerInvoice, recordInvoiceExport } from './invoices.js'
import { analyticsFromQuery } from './analytics.js'
import { listBranches } from './branches.js'
import { getUsage } from './usage.js'
import { needPayment, type PaymentRuntime } from './customer-http.js'
import { extendTrial, startTrial } from './trial.js'
import { resumeSubscription, suspendSubscription } from './suspension.js'
import { cancelAtPeriodEnd, cancelNow, resumeCancelled } from './cancellation.js'
import { assertCustomerNotRetiring, assertOrderNotRetiring, assertSubscriptionNotRetiring } from './tenant-deletion-read.js'
import { latestTenantDeletionRequest, listTenantDeletionRequests, tenantDeletionRunOf } from './tenant-deletion-read.js'
import { tenantDeletionMode } from './tenant-deletion-run.js'
import { withdrawDeletion } from './tenant-deletion.js'
import { adminLoginChangeSchema, changeAdminLogin, previewAdminLogin } from './admin-login.js'
import { createPaymentAttempt, handleProviderEvent, paymentAttemptView } from './payments.js'
import { generateRenewals, applyDunning } from './renewals.js'
import { chargeSavedCards } from './saved-card-charges.js'
import { removePaymentMethod } from './payment-method-removal.js'
import { disableAutoRenew } from './auto-renew.js'
import { SimulatorAdapter } from './payment-simulator.js'
import { refundCreditNote, requestInvoiceRefund } from './settlements.js'
import { recheckAutomaticRefund, recordReturnedRefund, releaseRefundHold } from './stuck-refund.js'
import { confirmBankTransfer, parseBankTransferInput } from './bank-transfer.js'
import { voidRenewalInvoice } from './renewal-void.js'
import { receiptFile, uploadReceipt, type ReceiptFile } from './receipts.js'
import { dismissTransferClaim, recordSalesTransfer, reviewTransfer } from './transfer-review.js'
import { processLog } from './process-log.js'
import { billingSettings, billingSettingsInputSchema, setBillingSettings } from './billing-settings.js'
import { refundTopup, topupRefundBodySchema } from './ai-topup.js'
import { aiBillingSettings } from './ai-ledger.js'
import { setAiBillingSettings } from './ai-billing-settings.js'
import { agreementApproveRequestSchema, agreementDraftSchema, agreementEditSchema, agreementIssueRequestSchema, agreementListQuerySchema, agreementWithdrawRequestSchema, aiBillingSettingsInputSchema, guidePricePutSchema, dismissTransferClaimRequestSchema, recordedTransferRequestSchema, transferReviewRequestSchema } from '@liwan/commercial-contracts'

/** The one route whose body is a file: http.ts reads it as bytes under the receipt limit. */
export const RECEIPT_UPLOAD_PATH = /^\/v1\/commercial\/invoices\/([^/]+)\/receipts$/

export async function paymentEventsHttp(pool: Pool, input: {method:string;pathname:string;raw:string;headers:IncomingHttpHeaders}, runtime?: PaymentRuntime) {
  const hit=/^\/v1\/commercial\/payment-events\/([^/]+)$/.exec(input.pathname)
  if(!hit)return null
  if(input.method!=='POST')throw new CommercialHttpError('not_found',404)
  // This endpoint is intentionally outside vendor auth: the adapter alone verifies raw provider bytes.
  const result=await handleProviderEvent(pool,{provider:hit[1]!,rawBody:input.raw,headers:input.headers,adapter:needPayment(runtime).adapter})
  return {status:result.status,data:result}
}
export async function routesB(pool: Pool, input: CommercialInput, url: URL, runtime?: PaymentRuntime) {
  const path=input.pathname.slice('/v1/commercial'.length),m=input.method
  const principal:Principal={actor_id:actorName({id:input.actor}),kind:'vendor',customer_id:null,tenant_id:null,capabilities:input.capabilities}
  if(path==='/customers'){
    if(m==='GET'){
      need(input,'vendor.read')
      return {status:200,data:await listCustomers(pool,url)}
    }
    if(m==='POST'){
      // A new customer is the start of tenant creation: its first deal provisions a tenant.
      need(input,'vendor.tenants.manage','vendor.subscriptions.manage')
      const {customer,replay}=await createCustomer(pool,parseCustomerCreate(input.raw))
      return {status:replay?200:201,data:customer}
    }
  }
  if(path==='/guide-prices'){
    if(m==='GET'){need(input,'vendor.subscriptions.manage');return {status:200,data:await listGuidePrices(pool)}}
    if(m==='PUT'){
      need(input,'vendor.pricing.manage')
      if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
      return {status:200,data:await putGuidePrices(pool,parseBody(input.raw,guidePricePutSchema),principal.actor_id)}
    }
  }
  if(path==='/agreements'){
    need(input,'vendor.subscriptions.manage')
    if(m==='GET'){
      const query=agreementListQuerySchema.safeParse(Object.fromEntries(url.searchParams))
      if(!query.success)throw new CommercialHttpError('invalid',422,String(query.error.issues[0]?.path[0]??'query'))
      return {status:200,data:await listAgreements(pool,query.data)}
    }
    if(m==='POST'){
      const body=parseBody(input.raw,agreementDraftSchema)
      const owner=(await pool.query('SELECT tenant_id FROM customers WHERE id=$1',[body.customer_id])).rows[0]
      if(!owner)throw new CommercialHttpError('not_found',404)
      // The first deal of a customer without a tenant provisions one: that is tenant creation.
      if(!owner.tenant_id)need(input,'vendor.tenants.manage')
      return {status:201,data:await createDraft(pool,body,{account:input.actor,principal})}
    }
  }
  const agreement=/^\/agreements\/([^/]+)(?:\/(issue|withdraw|approve))?$/.exec(path)
  if(agreement){
    const id=agreement[1]!,step=agreement[2]
    need(input,step==='approve'?'vendor.deals.approve':'vendor.subscriptions.manage')
    if(step==='approve'&&!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    const owner=z.uuid().safeParse(id).success?(await pool.query('SELECT c.tenant_id FROM agreements a JOIN customers c ON c.id=a.customer_id WHERE a.id=$1',[id])).rows[0]:undefined
    if(!owner)throw new CommercialHttpError('not_found',404)
    if(m==='GET'&&!step)return {status:200,data:await getAgreement(pool,id)}
    if(m==='POST'&&step==='approve')return {status:200,data:await approveAgreement(pool,id,parseBody(input.raw,agreementApproveRequestSchema),{account:input.actor,principal})}
    if(m==='POST'&&step==='withdraw')return {status:200,data:await withdrawIssued(pool,id,parseBody(input.raw,agreementWithdrawRequestSchema),principal,runtime?.adapter??undefined)}
    const writes=(m==='PATCH'&&!step)||(m==='POST'&&step==='issue')
    if(writes&&!owner.tenant_id)need(input,'vendor.tenants.manage')
    if(m==='PATCH'&&!step)return {status:200,data:await editDraft(pool,id,parseBody(input.raw,agreementEditSchema))}
    if(m==='POST'&&step==='issue'){const answer=await issueAgreement(pool,id,parseBody(input.raw,agreementIssueRequestSchema),principal);return {status:answer.replay?200:201,data:answer}}
    throw new CommercialHttpError('not_found',404)
  }
  if(path==='/attention'&&m==='GET'){
    need(input,'vendor.read')
    const customerId=url.searchParams.get('customer_id')
    if(customerId!==null&&!z.uuid().safeParse(customerId).success)throw new CommercialHttpError('invalid',422,'customer_id')
    return {status:200,data:await attention(pool,input.capabilities.includes('vendor.billing.manage'),customerId,input.capabilities.includes('vendor.deals.approve'),input.capabilities.includes('vendor.subscriptions.manage'))}
  }
  if(path==='/clients'&&m==='GET'){need(input,'vendor.read');return {status:200,data:await listClients(pool,url)}}
  // Workspace deletions are asked and confirmed only by the customer; the vendor sees every request and can withdraw one on the customer's behalf.
  if(path==='/deletion-requests'&&m==='GET'){
    need(input,'vendor.read')
    const state=url.searchParams.get('state')
    if(state!==null&&!tenantDeletionStateSchema.safeParse(state).success)throw new CommercialHttpError('invalid',422,'state')
    return {status:200,data:await listTenantDeletionRequests(pool,state)}
  }
  // The run of a deletion (frozen plan, pre-checks, step ledger) is read-only: the vendor's only act on it is the withdrawal below, and only before the point of no return.
  const deletionRun=/^\/customers\/([^/]+)\/deletion\/run$/.exec(path)
  if(deletionRun&&m==='GET'){
    need(input,'vendor.read')
    if(!z.uuid().safeParse(deletionRun[1]).success||!(await pool.query('SELECT 1 FROM customers WHERE id=$1',[deletionRun[1]])).rowCount)throw new CommercialHttpError('not_found',404)
    return {status:200,data:{run:await tenantDeletionRunOf(pool,deletionRun[1]!,tenantDeletionMode(process.env))}}
  }
  const deletion=/^\/customers\/([^/]+)\/deletion(\/withdraw)?$/.exec(path)
  if(deletion&&((!deletion[2]&&m==='GET')||(deletion[2]&&m==='POST'))){
    // The capability is checked before the customer is looked up, so a role without it learns nothing about any id.
    if(deletion[2]){need(input,'vendor.subscriptions.manage');if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)}
    else need(input,'vendor.read')
    if(!z.uuid().safeParse(deletion[1]).success||!(await pool.query('SELECT 1 FROM customers WHERE id=$1',[deletion[1]])).rowCount)throw new CommercialHttpError('not_found',404)
    if(!deletion[2])return {status:200,data:{deletion:await latestTenantDeletionRequest(pool,deletion[1]!)}}
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000)}))
    await withdrawDeletion(pool,{customer_id:deletion[1]!,by:'vendor',actor:principal.actor_id,client_address:input.clientAddress??null,reason:body.reason})
    return {status:200,data:{deletion:await latestTenantDeletionRequest(pool,deletion[1]!)}}
  }
  // The address on record receives every control-plane mail for the workspace, so only the vendor changes it, with a reason and a fresh step-up.
  const adminLogin=/^\/customers\/([^/]+)\/admin-login$/.exec(path)
  if(adminLogin&&m==='PATCH'){
    need(input,'vendor.subscriptions.manage')
    if(!z.uuid().safeParse(adminLogin[1]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBody(input.raw,adminLoginChangeSchema)
    // A dry run changes nothing, so it needs no step-up; the real change does.
    if(body.dry_run)return {status:200,data:{preview:await previewAdminLogin(pool,adminLogin[1]!,body.admin_login)}}
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    const change=await changeAdminLogin(pool,{customer_id:adminLogin[1]!,admin_login:body.admin_login,reason:body.reason!,actor:principal.actor_id,client_address:input.clientAddress??null})
    return {status:200,data:{change}}
  }
  const customerDetail=/^\/customers\/([^/]+)$/.exec(path)
  if(m==='GET'&&customerDetail){need(input,'vendor.read');if(!z.uuid().safeParse(customerDetail[1]).success)throw new CommercialHttpError('not_found',404);const customer=(await pool.query('SELECT * FROM customers WHERE id=$1',[customerDetail[1]])).rows[0];if(!customer)throw new CommercialHttpError('not_found',404);return {status:200,data:await customerView(pool,customer)}}
  const subscription=/^\/subscriptions\/([^/]+)(?:\/(branches|usage))?$/.exec(path)
  if(m==='GET'&&subscription){
    need(input,'vendor.read')
    if(!z.uuid().safeParse(subscription[1]).success)throw new CommercialHttpError('not_found',404)
    const row=(await pool.query('SELECT customer_id FROM subscriptions WHERE id=$1',[subscription[1]])).rows[0]
    if(!row)throw new CommercialHttpError('not_found',404)
    const view=await getSubscription(pool,row.customer_id)
    if(subscription[2]==='branches')return {status:200,data:await listBranches(pool,view.id)}
    if(subscription[2]==='usage')return {status:200,data:await getUsage(pool,{tenant_id:view.tenant_id!,limits:Object.fromEntries(Object.entries(view.applied?.entitlement.features??{}).filter(([,v])=>v===null||typeof v==='number')) as Record<string,number|null>})}
    return {status:200,data:view}
  }
  const startTrialPath=/^\/customers\/([^/]+)\/trial$/.exec(path)
  if(m==='POST'&&startTrialPath){
    need(input,'vendor.subscriptions.manage')
    if(!z.uuid().safeParse(startTrialPath[1]).success)throw new CommercialHttpError('not_found',404)
    const owner=(await pool.query('SELECT tenant_id FROM customers WHERE id=$1',[startTrialPath[1]])).rows[0]
    if(!owner)throw new CommercialHttpError('not_found',404)
    await assertCustomerNotRetiring(pool,startTrialPath[1]!)
    // The trial's order provisions the tenant of a customer that has none yet: that is tenant creation.
    if(!owner.tenant_id)need(input,'vendor.tenants.manage')
    const result=await startTrial(pool,{customer_id:startTrialPath[1],request:parseBody(input.raw,quoteRequestSchema.omit({subscription_id:true})),principal})
    return {status:result.replay?200:201,data:result}
  }
  const trial=/^\/trials\/([^/]+)\/extend$/.exec(path)
  if(m==='POST'&&trial){
    need(input,'vendor.subscriptions.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(trial[1]).success)throw new CommercialHttpError('not_found',404)
    await assertSubscriptionNotRetiring(pool,trial[1]!)
    const body=parseBody(input.raw,z.strictObject({days:z.number().int().min(1).max(365),reason:z.string().trim().min(3).max(1000)}))
    return {status:200,data:await extendTrial(pool,{subscription_id:trial[1]!,days:body.days,reason:body.reason,actor:principal.actor_id})}
  }
  const suspension=/^\/subscriptions\/([^/]+)\/(suspend|resume)$/.exec(path)
  if(m==='POST'&&suspension){
    need(input,'vendor.subscriptions.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(suspension[1]).success)throw new CommercialHttpError('not_found',404)
    await assertSubscriptionNotRetiring(pool,suspension[1]!)
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000)}))
    const act=suspension[2]==='suspend'?suspendSubscription:resumeSubscription
    await act(pool,{subscription_id:suspension[1],reason:body.reason,actor:principal.actor_id})
    const owner=(await pool.query('SELECT customer_id FROM subscriptions WHERE id=$1',[suspension[1]])).rows[0]
    return {status:200,data:await getSubscription(pool,owner.customer_id)}
  }
  const renewalCancel=/^\/subscriptions\/([^/]+)\/(cancel-renewal|resume-renewal)$/.exec(path)
  if(m==='POST'&&renewalCancel){
    need(input,'vendor.subscriptions.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(renewalCancel[1]).success)throw new CommercialHttpError('not_found',404)
    await assertSubscriptionNotRetiring(pool,renewalCancel[1]!)
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000)}))
    const act=renewalCancel[2]==='cancel-renewal'?cancelAtPeriodEnd:resumeCancelled
    return {status:200,data:await act(pool,{subscription_id:renewalCancel[1],by:'vendor',actor:principal.actor_id,reason:body.reason,now:new Date()})}
  }
  const cancelled=/^\/subscriptions\/([^/]+)\/cancel-now$/.exec(path)
  if(m==='POST'&&cancelled){
    need(input,'vendor.subscriptions.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(cancelled[1]).success)throw new CommercialHttpError('not_found',404)
    await assertSubscriptionNotRetiring(pool,cancelled[1]!)
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000)}))
    return {status:200,data:await cancelNow(pool,{subscription_id:cancelled[1]!,actor:principal.actor_id,reason:body.reason,now:new Date()})}
  }
  const cardRemoval=/^\/subscriptions\/([^/]+)\/payment-methods\/([^/]+)\/remove$/.exec(path)
  if(m==='POST'&&cardRemoval){
    need(input,'vendor.subscriptions.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(cardRemoval[1]).success||!z.uuid().safeParse(cardRemoval[2]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000)}))
    const owner=(await pool.query('SELECT customer_id FROM subscriptions WHERE id=$1',[cardRemoval[1]])).rows[0]
    if(!owner)throw new CommercialHttpError('not_found',404)
    await removePaymentMethod(pool,needPayment(runtime).adapter,{by:'vendor',actor:principal.actor_id,reason:body.reason,customer_id:owner.customer_id,payment_method_id:cardRemoval[2]!})
    return {status:200,data:await getSubscription(pool,owner.customer_id)}
  }
  const autoRenewOff=/^\/subscriptions\/([^/]+)\/disable-auto-renew$/.exec(path)
  if(m==='POST'&&autoRenewOff){
    need(input,'vendor.subscriptions.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(autoRenewOff[1]).success)throw new CommercialHttpError('not_found',404)
    await assertSubscriptionNotRetiring(pool,autoRenewOff[1]!)
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000)}))
    const owner=await transaction(pool,async client=>{
      const row=(await client.query('SELECT id,customer_id FROM subscriptions WHERE id=$1 FOR UPDATE',[autoRenewOff[1]])).rows[0]
      if(!row)throw new CommercialHttpError('not_found',404)
      await disableAutoRenew(client,row.id,{actor:principal.actor_id,reason:body.reason})
      return row as {customer_id:string}
    })
    return {status:200,data:await getSubscription(pool,owner.customer_id)}
  }
  if(m==='POST'&&path==='/customer-terms'){need(input,'vendor.pricing.manage','vendor.subscriptions.manage');return {status:201,data:await createCustomerTerms(pool,parseBody(input.raw,z.unknown()),principal)}}
  if(m==='POST'&&path==='/customer-quotes'){
    need(input,'vendor.subscriptions.manage')
    const body=parseBody(input.raw,quoteRequestSchema.extend({customer_id:z.uuid(),terms:customerTermsRevisionSchema.omit({id:true,customer_id:true,reason:true}).optional(),preview:z.literal(true).optional()}));const {customer_id,terms,preview,...request}=body
    await assertCustomerNotRetiring(pool,customer_id)
    if(terms||preview){
      if(request.terms_revision_id)throw new CommercialHttpError('invalid',422,'terms_revision_id')
      // A draft prices its own terms; a plain preview prices the terms in force (none before the first order), never the newest saved ones.
      const previewTerms=terms?customerTermsRevisionSchema.parse({...terms,id:randomUUID(),customer_id,reason:'Draft terms preview'}):await appliedTermsOf(pool,customer_id)
      const quote=await buildQuote(pool,{customer_id,request,previewTerms})
      return {status:200,data:{...quote,preview:true}}
    }
    return {status:201,data:await createQuoteForCustomer(pool,{customer_id,request})}
  }
  if(m==='POST'&&path==='/orders'){
    need(input,'vendor.subscriptions.manage')
    const body=parseBody(input.raw,acceptQuoteRequestSchema)
    // An order for a customer without a tenant provisions one on fulfilment: that is tenant creation.
    const owner=(await pool.query('SELECT c.tenant_id,q.customer_id FROM commercial_quotes q JOIN customers c ON c.id::text=q.customer_id WHERE q.id=$1',[body.quote_id])).rows[0]
    if(owner)await assertCustomerNotRetiring(pool,owner.customer_id)
    if(owner&&!owner.tenant_id)need(input,'vendor.tenants.manage')
    const result=await acceptQuote(pool,body,principal);return {status:result.replay?200:201,data:result}
  }
  const cancel=/^\/orders\/([^/]+)\/cancel$/.exec(path)
  if(cancel&&m==='POST'){
    need(input,'vendor.subscriptions.manage')
    if(!z.uuid().safeParse(cancel[1]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBody(input.raw,cancelOrderBodySchema)
    return {status:200,data:await cancelOrder(pool,{order_id:cancel[1]!,principal,reason:body.reason,adapter:runtime?.adapter ?? undefined})}
  }
  if(m==='GET'&&path==='/invoices'){need(input,'vendor.invoices.read');const customer=url.searchParams.get('customer_id');if(customer&&!z.uuid().safeParse(customer).success)throw new CommercialHttpError('invalid',422,'customer_id');const status=url.searchParams.get('status');if(status&&!invoiceStatusSchema.safeParse(status).success)throw new CommercialHttpError('invalid',422,'status');const page=(f:string,d:number,max:number)=>{const raw=url.searchParams.get(f);if(raw===null)return d;if(!/^\d+$/.test(raw)||Number(raw)>max)throw new CommercialHttpError('invalid',422,f);return Number(raw)};const limit=page('limit',50,200);if(limit<1)throw new CommercialHttpError('invalid',422,'limit');return {status:200,data:await listVendorInvoices(pool,{customer_id:customer??undefined,status:status??undefined,limit,offset:page('offset',0,Number.MAX_SAFE_INTEGER)})}}
  if(m==='GET'&&path==='/analytics'){need(input,'vendor.billing.manage');return {status:200,data:await analyticsFromQuery(pool,url)}}
  const invoice=/^\/invoices\/([^/]+)$/.exec(path)
  if(m==='GET'&&invoice){need(input,'vendor.invoices.read');if(!z.uuid().safeParse(invoice[1]).success)throw new CommercialHttpError('not_found',404);const data=await getVendorInvoice(pool,invoice[1]!);if(!data)throw new CommercialHttpError('not_found',404);return {status:200,data}}
  // The vendor records that a bank transfer arrived; the order is then paid through the ordinary settlement path.
  // The audit event of an export: the console posts the filters and the row count before the file is made.
  if(m==='POST'&&path==='/invoices/export'){needGrant(input,'vendor.invoices.read');return {status:201,data:await recordInvoiceExport(pool,{...parseBody(input.raw,invoiceExportSchema),actor:principal.actor_id})}}
  // The printable document: what the customer prints, never the operator's own reasons or names.
  const document=/^\/invoices\/([^/]+)\/document$/.exec(path)
  if(m==='GET'&&document){need(input,'vendor.invoices.read');if(!z.uuid().safeParse(document[1]).success)throw new CommercialHttpError('not_found',404);const data=await getCustomerInvoice(pool,document[1]!);if(!data)throw new CommercialHttpError('not_found',404);return {status:200,data}}
  const transfer=/^\/invoices\/([^/]+)\/bank-transfer$/.exec(path)
  if(m==='POST'&&transfer){
    need(input,'vendor.billing.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(transfer[1]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBankTransferInput(parseBody(input.raw,z.unknown()))
    return {status:201,data:await confirmBankTransfer(pool,{invoice_id:transfer[1]!,operator:principal.actor_id,...body,adapter:runtime?.adapter ?? undefined})}
  }
  // A receipt is evidence for either team's recording: sales for the transfer it records, finance for the one it confirms.
  const receiptUpload=RECEIPT_UPLOAD_PATH.exec(input.pathname)
  if(m==='POST'&&receiptUpload){
    if(!input.capabilities.includes('vendor.subscriptions.manage'))needGrant(input,'vendor.billing.manage')
    if(!z.uuid().safeParse(receiptUpload[1]).success)throw new CommercialHttpError('not_found',404)
    if(!input.upload)throw new CommercialHttpError('invalid',422,'content')
    const result=await uploadReceipt(pool,{invoice_id:receiptUpload[1]!,...input.upload,actor:principal.actor_id})
    return {status:result.replay?200:201,data:result.receipt}
  }
  const receipt=/^\/receipts\/([^/]+)$/.exec(path)
  if(m==='GET'&&receipt){
    need(input,'vendor.invoices.read')
    if(!z.uuid().safeParse(receipt[1]).success)throw new CommercialHttpError('not_found',404)
    return {status:200,data:null,file:await receiptFile(pool,receipt[1]!)}
  }
  const recordedTransfer=/^\/invoices\/([^/]+)\/recorded-transfer$/.exec(path)
  if(m==='POST'&&recordedTransfer){
    need(input,'vendor.subscriptions.manage')
    if(!z.uuid().safeParse(recordedTransfer[1]).success)throw new CommercialHttpError('not_found',404)
    const result=await recordSalesTransfer(pool,{invoice_id:recordedTransfer[1]!,actor:principal.actor_id,body:parseBody(input.raw,recordedTransferRequestSchema),adapter:runtime?.adapter ?? undefined})
    return {status:result.replay?200:201,data:result}
  }
  const transferReview=/^\/invoices\/([^/]+)\/transfer-review$/.exec(path)
  if(m==='POST'&&transferReview){
    need(input,'vendor.billing.manage')
    if(!z.uuid().safeParse(transferReview[1]).success)throw new CommercialHttpError('not_found',404)
    return {status:200,data:await reviewTransfer(pool,{invoice_id:transferReview[1]!,reviewer:principal.actor_id,review:parseBody(input.raw,transferReviewRequestSchema),adapter:runtime?.adapter ?? undefined})}
  }
  const claimDismissal=/^\/invoices\/([^/]+)\/transfer-claim\/dismiss$/.exec(path)
  if(m==='POST'&&claimDismissal){
    need(input,'vendor.billing.manage')
    if(!z.uuid().safeParse(claimDismissal[1]).success)throw new CommercialHttpError('not_found',404)
    return {status:200,data:await dismissTransferClaim(pool,{invoice_id:claimDismissal[1]!,reviewer:principal.actor_id,...parseBody(input.raw,dismissTransferClaimRequestSchema)})}
  }
  const processSteps=/^\/customers\/([^/]+)\/process-log$/.exec(path)
  if(m==='GET'&&processSteps){
    need(input,'vendor.invoices.read')
    if(!z.uuid().safeParse(processSteps[1]).success||!(await pool.query('SELECT 1 FROM customers WHERE id=$1',[processSteps[1]])).rowCount)throw new CommercialHttpError('not_found',404)
    const page=z.coerce.number().int().min(1).max(10000).safeParse(url.searchParams.get('page')??1)
    if(!page.success)throw new CommercialHttpError('invalid',422,'page')
    return {status:200,data:await processLog(pool,processSteps[1]!,page.data)}
  }
  // Voiding an unpaid renewal invoice ends a debt and may end the subscription: it needs both the billing and the subscription grants, and a fresh step-up.
  const voidInvoice=/^\/invoices\/([^/]+)\/void$/.exec(path)
  if(m==='POST'&&voidInvoice){
    need(input,'vendor.billing.manage','vendor.subscriptions.manage')
    if(!z.uuid().safeParse(voidInvoice[1]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBody(input.raw,voidRenewalInvoiceRequestSchema)
    return {status:200,data:await voidRenewalInvoice(pool,{invoice_id:voidInvoice[1]!,actor:principal.actor_id,...body})}
  }
  // Vendor-editable billing settings: the refund window and the bank account customers transfer to.
  if(path==='/billing-settings'){
    need(input,'vendor.read')
    if(m==='GET')return {status:200,data:await billingSettings(pool)}
    if(m!=='PATCH'&&m!=='POST')throw new CommercialHttpError('not_found',404)
    need(input,'vendor.billing.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    return {status:200,data:await setBillingSettings(pool,{...parseBody(input.raw,billingSettingsInputSchema),operator:principal.actor_id})}
  }
  // Vendor-wide AI billing: the top-up amounts on offer, the conversion rate and the free allowances.
  if(path==='/ai-billing-settings'){
    need(input,'vendor.read')
    if(m==='GET')return {status:200,data:await aiBillingSettings(pool)}
    if(m!=='PATCH'&&m!=='POST')throw new CommercialHttpError('not_found',404)
    need(input,'vendor.billing.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    return {status:200,data:await setAiBillingSettings(pool,{...parseBody(input.raw,aiBillingSettingsInputSchema),operator:principal.actor_id})}
  }
  // Refund of an AI top-up order: inside the refund window and only if none of it was used (the operator states the used units).
  const topupRefund=/^\/ai-topups\/([^/]+)\/refund$/.exec(path)
  if(topupRefund&&m==='POST'){
    need(input,'vendor.billing.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(topupRefund[1]).success)throw new CommercialHttpError('not_found',404)
    return {status:200,data:await refundTopup(pool,{order_id:topupRefund[1]!,actor:{issuer:input.issuer,actorUid:input.actor},...parseBody(input.raw,topupRefundBodySchema)})}
  }
  const payment=/^\/orders\/([^/]+)\/payment-attempts$/.exec(path)
  if(payment&&(m==='POST'||m==='GET')){
    need(input,'vendor.billing.manage');if(!z.uuid().safeParse(payment[1]).success)throw new CommercialHttpError('not_found',404)
    const order=(await pool.query('SELECT customer_id FROM orders WHERE id=$1',[payment[1]])).rows[0];if(!order)throw new CommercialHttpError('not_found',404)
    if(m==='GET'){const rows=(await pool.query('SELECT * FROM payment_attempts WHERE order_id=$1 ORDER BY created_at DESC',[payment[1]])).rows;return {status:200,data:{items:rows.map(paymentAttemptView),total:rows.length}}}
    await assertOrderNotRetiring(pool,payment[1]!)
    parseBody(input.raw||'{}',z.strictObject({idempotency_key:z.uuid().optional()}));return {status:201,data:await createPaymentAttempt(pool,{order_id:payment[1]!,customer_id:order.customer_id,...needPayment(runtime)})}
  }
  const refund=/^\/invoice-adjustments\/([^/]+)\/refund$/.exec(path)
  if(refund&&m==='POST'){
    need(input,'vendor.billing.manage')
    if(!z.uuid().safeParse(refund[1]).success)throw new CommercialHttpError('not_found',404)
    return {status:200,data:await refundCreditNote(pool,{adjustment_id:refund[1]!,actor:{issuer:input.issuer,actorUid:input.actor},request:parseBody(input.raw,refundCreditNoteRequestSchema)})}
  }
  // An automatic refund the worker cannot finish: the operator checks the provider again, lifts its hold or records the returned money, never moves money (the worker is the only path that does).
  const stuckRefund=/^\/invoice-adjustments\/([^/]+)\/automatic-refund\/(check|release|record)$/.exec(path)
  if(stuckRefund&&m==='POST'){
    needGrant(input,'vendor.billing.manage')
    const [,id,action]=stuckRefund
    if(action!=='check'&&!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(id).success)throw new CommercialHttpError('not_found',404)
    const actor={issuer:input.issuer,actorUid:input.actor},adapter=runtime?.adapter ?? undefined
    if(action==='check')return {status:200,data:await recheckAutomaticRefund(pool,{adjustment_id:id!,actor,adapter})}
    if(action==='release')return {status:200,data:await releaseRefundHold(pool,{adjustment_id:id!,actor,adapter,...parseBody(input.raw,releaseRefundHoldRequestSchema)})}
    return {status:200,data:await recordReturnedRefund(pool,{adjustment_id:id!,actor,...parseBody(input.raw,recordReturnedRefundRequestSchema)})}
  }
  // A2: the customer asked for their money back inside the window and there is no note yet. Creates the pending
  // vendor credit note for the full invoice; recording the provider reference is the existing refund route above.
  const refundRequest=/^\/invoices\/([^/]+)\/refund-request$/.exec(path)
  if(refundRequest&&m==='POST'){
    need(input,'vendor.billing.manage')
    if(!input.stepUpFresh)throw new CommercialHttpError('step_up_required',403)
    if(!z.uuid().safeParse(refundRequest[1]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBody(input.raw,z.strictObject({reason:z.string().trim().min(3).max(1000),units_used:topupRefundBodySchema.shape.units_used.optional(),requested_on:z.iso.date().optional()}))
    return {status:201,data:await requestInvoiceRefund(pool,{invoice_id:refundRequest[1]!,actor:{issuer:input.issuer,actorUid:input.actor},reason:body.reason,units_used:body.units_used,requested_on:body.requested_on})}
  }
  const settle=/^\/payment-simulator\/([^/]+)\/settle$/.exec(path)
  if(settle){
    // Never construct a second adapter: use the API process's payment runtime.
    const adapter=runtime?.adapter
    if(m!=='POST'||process.env.NODE_ENV==='production'||!(adapter instanceof SimulatorAdapter))throw new CommercialHttpError('not_found',404)
    need(input,'vendor.billing.manage')
    if(!z.uuid().safeParse(settle[1]).success)throw new CommercialHttpError('not_found',404)
    const body=parseBody(input.raw,z.strictObject({outcome:z.enum(['succeeded','failed','canceled'])}))
    const attempt=(await pool.query('SELECT id,order_id,provider,mode,provider_ref,amount_minor,currency,exponent FROM payment_attempts WHERE id=$1',[settle[1]])).rows[0]
    if(!attempt||attempt.provider!=='simulator'||attempt.mode!=='simulator'||!attempt.provider_ref)throw new CommercialHttpError('not_found',404)
    // A process restart loses memory: re-adopt this attempt's own simulator ref, never a recycled or foreign one.
    if(!adapter.adopt(attempt))throw new CommercialHttpError('not_found',404)
    const known=await adapter.lookupByAttemptId(settle[1]!)
    if(!known||known.provider_ref!==attempt.provider_ref)throw new CommercialHttpError('not_found',404)
    adapter.settle(attempt.provider_ref,body.outcome)
    const result=await handleProviderEvent(pool,{provider:'simulator',rawBody:adapter.webhookBody(attempt.provider_ref),headers:{},adapter})
    return {status:result.status,data:{...result,simulated:true}}
  }
  if(m==='POST'&&path==='/renewals/run'){
    need(input,'vendor.billing.manage');const body=parseBody(input.raw||'{}',z.strictObject({now:z.iso.datetime().optional()}));if(body.now&&process.env.NODE_ENV==='production')throw new CommercialHttpError('forbidden',403)
    const now=body.now?new Date(body.now):new Date(),paymentRuntime=needPayment(runtime)
    const generated=await generateRenewals(pool,{now,returnOrigin:paymentRuntime.returnOrigin});await chargeSavedCards(pool,{now,...paymentRuntime});const dunning=await applyDunning(pool,{now});return {status:200,data:{generated,dunning}}
  }
  return null
}

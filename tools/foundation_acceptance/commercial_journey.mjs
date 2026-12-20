import assert from 'node:assert/strict'
import { randomBytes, randomUUID } from 'node:crypto'
import { cookieHeader, waitFor } from './lib.mjs'

const reason = 'Isolated commercial acceptance'
const cadence = { unit: 'month', count: 1 }
const requireStatus = (response, status, description) => {
  assert.equal(response.status, status, `${description} (${response.body?.code ?? 'no_code'})`)
  return response.body
}

export async function commercialJourney({ send, stepUp, version, readOrder, edge, controlOrigin, mailOrigin, record, signInvitationAccept }) {
  const request = (path, body) => send(`/v1/commercial${path}`, { body })
  await stepUp()
  const release = requireStatus(await request('/catalog/releases', { catalog_version: version, reason }), 201, 'catalog release')
  const sellable = release.applications.find(app => app.sellable && !app.requires_apps.length)
  assert.ok(sellable, 'sellable application expected')

  const login = 'commercial-admin@foundation.test'
  const company = 'Commercial acceptance company'
  const customer = requireStatus(await request('/customers', { name: company, admin_name: 'Commercial acceptance admin', admin_login: login, request_id: randomUUID() }), 201, 'create vendor customer')
  assert.equal(customer.tenant_id, null)
  const draft = requireStatus(await request('/agreements', { customer_id: customer.id, terms: {
    catalog_release_id: release.id, apps: [sellable.id], users: 3, storage_mb: 20480, extra_branches: 0, ai_allowance_units: null,
    trial_days: 0, cadence, term_months: 12, end_date: null, recurring_minor: 9900, setup_fee_minor: 0, currency: 'SAR', exponent: 2, starts: 'now',
  } }), 201, 'agreement draft')
  // No guide price is set here, so every deal waits for the owner's approval.
  assert.equal(draft.needs_approval, true)
  await stepUp()
  const approved = requireStatus(await request(`/agreements/${draft.id}/approve`, { edit_revision: draft.edit_revision, digest: draft.digest, reason }), 200, 'approve agreement')
  const issueRequest = { edit_revision: approved.edit_revision, idempotency_key: randomUUID() }
  const { order } = requireStatus(await request(`/agreements/${draft.id}/issue`, issueRequest), 201, 'first paid order')
  assert.equal(order.payment_state, 'awaiting_payment')
  assert.equal(requireStatus(await request(`/agreements/${draft.id}/issue`, issueRequest), 200, 'issue replay').order.id, order.id)
  const attempt = requireStatus(await request(`/orders/${order.id}/payment-attempts`, { idempotency_key: randomUUID() }), 201, 'simulation attempt')
  const settlement = requireStatus(await request(`/payment-simulator/${attempt.id}/settle`, { outcome: 'succeeded' }), 200, 'simulate provider success')
  record('vendor order was settled through the simulator', settlement.simulated === true && settlement.outcome === 'accepted')

  let active
  await waitFor(async () => {
    active = await readOrder(order.id)
    assert.ok(!['failed', 'needs_intervention'].includes(active?.fulfillment_state), 'commercial worker failed')
    return active?.payment_state === 'paid' && active.fulfillment_state === 'applied' && active.host &&
      active.state === 'active' && active.applied_revision_id === order.target_revision_id
  }, 'commercial payment, provisioning, and activation', 30 * 60_000)
  record('real shared worker activated the paid subscription and published its tenant', true)

  let mail
  await waitFor(async () => {
    const response = await fetch(new URL('/api/v1/messages', mailOrigin), { signal: AbortSignal.timeout(3000) })
    assert.equal(response.status, 200)
    mail = (await response.json()).messages.find(message => message.Subject.includes('Invitation to administer') && message.To.some(to => to.Address === login))
    return Boolean(mail)
  }, 'first administrator invitation')
  const message = await fetch(new URL(`/api/v1/message/${mail.ID}`, mailOrigin), { signal: AbortSignal.timeout(3000) })
  assert.equal(message.status, 200)
  const invitationLink = (await message.json()).Text.match(/https:\/\/[^\s<>]+\/invite\/accept#token=[A-Za-z0-9_-]+/u)?.[0]
  assert.ok(invitationLink, 'captured invitation contains an acceptance link')
  const url = new URL(invitationLink)
  assert.equal(url.origin, `https://${active.host}`)
  const token = new URLSearchParams(url.hash.slice(1)).get('token')
  assert.ok(token)
  record('SMTP capture received the real invitation to the new tenant', true)

  const password = `Acceptance-${randomBytes(24).toString('hex')}`
  const accept = () => fetch(new URL('/v1/invitations/accept', controlOrigin), {
    method: 'POST', headers: { 'Content-Type': 'application/json', ...signInvitationAccept(active.tenant_id) }, body: JSON.stringify({ token, password }),
    signal: AbortSignal.timeout(230000),
  })
  assert.equal((await accept()).status, 200, 'accept invitation via the public control endpoint')
  assert.equal((await accept()).status, 400, 'invitation replay must be refused')
  const signedIn = await edge(active.host, '/api/auth/login', { method: 'POST', body: JSON.stringify({ login, password }) })
  assert.equal(signedIn.status, 200)
  const preSession = cookieHeader(signedIn.headers['set-cookie'])
  assert.equal(JSON.parse(signedIn.text).mfa, 'code', 'password must leave a second step pending')
  const sent = await edge(active.host, '/api/auth/code', { method: 'POST', cookie: preSession, body: JSON.stringify({ channel: 'email' }) })
  assert.equal(sent.status, 200, 'send the sign-in code')
  let code
  await waitFor(async () => {
    const response = await fetch(new URL('/api/v1/messages', mailOrigin), { signal: AbortSignal.timeout(3000) })
    assert.equal(response.status, 200)
    const newest = (await response.json()).messages.find(item => /^\d{6} · /u.test(item.Subject) && item.To.some(to => to.Address === login))
    if (!newest) return false
    const result = await fetch(new URL(`/api/v1/message/${newest.ID}`, mailOrigin), { signal: AbortSignal.timeout(3000) })
    assert.equal(result.status, 200)
    code = (await result.json()).Text.match(/^(\d{6})$/mu)?.[1]
    return Boolean(code)
  }, 'first administrator email verification')
  const verified = await edge(active.host, '/api/auth/verify', { method: 'POST', cookie: preSession, body: JSON.stringify({ code }) })
  assert.equal(verified.status, 200, 'verify the first administrator email code')
  const cookie = cookieHeader([...signedIn.headers['set-cookie'], ...verified.headers['set-cookie']])
  const me = await edge(active.host, '/api/v1/me', { cookie })
  assert.equal(me.status, 200)
  const identity = JSON.parse(me.text)
  record('the invited first administrator signed into their own tenant through the TLS edge', identity.login === login && identity.company?.name === company)
  return { id: active.tenant_id, host: active.host, database: active.database_name, filestore: active.filestore, order: order.id }
}

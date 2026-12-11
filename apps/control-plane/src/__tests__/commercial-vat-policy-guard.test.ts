import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { randomUUID } from 'node:crypto'
import { url, setup, client, money, monthly } from './commercial-helpers.js'
import { createQuoteForCustomer, previewQuote } from '../commercial/quotes.js'
import { digestOf } from '../commercial/lifecycle.js'
import { planContent } from '../commercial/plans.js'
import { CONTROL_PLANE_ISSUES_TAX_INVOICES, VAT_POLICY_UNSUPPORTED } from '../commercial/policies.js'
import { loadPublicPlanOffer } from '../signup/offer.js'

const VAT_POLICY = '6f1c3d8e-0000-4000-8000-000000000001'
const NONE_POLICY = '6f1c3d8e-0000-4000-8000-000000000002'
const suite = url ? describe : describe.skip
// The control plane has no tax-invoice path, so a plan pinned to the 15% policy would charge VAT with no tax invoice.
suite('commercial VAT policy guard', () => {
  const pool = new Pool({ connectionString: url, max: 5 })
  const api = client(pool)
  const reason = 'Test VAT policy guard'
  const planBody = (over: any = {}) => ({ name: `V ${randomUUID()}`, audience: { kind: 'public' }, term_months: 12, currency: 'SAR',
    prices: [{ cadence: monthly, amount: money(10000) }], platform_limits: {}, included_bundle_revision_ids: [], optional_bundle_revision_ids: [],
    included_extra_branches: 1, extra_branch_prices: [{ cadence: monthly, amount: money(5000) }], extra_branches_limit: null,
    included_users: 1, included_storage_mb: 0, storage_step_mb: 10240, storage_step_threshold_mb: 102400, storage_large_step_mb: 102400,
    user_prices: [{ cadence: monthly, amount: money(0) }], storage_prices: [{ cadence: monthly, amount: money(0) }], policy_revision_id: NONE_POLICY,
    trial_days: 0, grace_days: 0, auto_suspend: true, auto_renew_allowed: true, ...over })
  const quoteRequest = (planRevisionId: string) => ({ kind: 'new', plan_revision_id: planRevisionId, bundle_revision_ids: [], cadence: monthly,
    requested_extra_branches: 0, requested_users: 1, requested_storage_mb: 0 })
  const customer = async () => {
    const id = randomUUID()
    await pool.query('INSERT INTO customers(id,name,admin_name,admin_login) VALUES($1,$2,$3,$4)', [id, 'VAT guard customer', 'Manager', 'vat-guard@example.test'])
    return id
  }
  /** Stored dev data from before the guard: a plan revision pinned to the VAT policy, moved to `status` by direct SQL. */
  async function storedVatRevision(status: 'draft' | 'validated' | 'published', over: any = {}) {
    const created = await api('POST', '/plans', planBody(over))
    const id = created.body.id as string
    const row = (await pool.query('SELECT * FROM plan_revisions WHERE id=$1', [id])).rows[0]
    const digest = digestOf(planContent({ ...row, policy_revision_id: VAT_POLICY }))
    await pool.query('UPDATE plan_revisions SET policy_revision_id=$2,content_digest=$3,edit_revision=edit_revision+1 WHERE id=$1', [id, VAT_POLICY, digest])
    if (status !== 'draft') await pool.query("UPDATE plan_revisions SET status='validated',validated_digest=content_digest,edit_revision=edit_revision+1 WHERE id=$1", [id])
    if (status === 'published') await pool.query("UPDATE plan_revisions SET status='published',available=true,published_at=now(),edit_revision=edit_revision+1 WHERE id=$1", [id])
    return (await pool.query('SELECT * FROM plan_revisions WHERE id=$1', [id])).rows[0]
  }
  beforeAll(async () => {
    const { version } = await setup(pool)
    await api('POST', '/catalog/releases', { catalog_version: version, reason })
  })
  afterAll(async () => { await pool.end() })

  it('is on while the control plane issues no tax invoice', () => {
    expect(CONTROL_PLANE_ISSUES_TAX_INVOICES).toBe(false)
  })
  it('keeps the VAT policy approved and listed', async () => {
    expect((await api('GET', '/policies')).body.items.find((p: any) => p.id === VAT_POLICY)).toMatchObject({ tax: { kind: 'vat_exclusive', rate_bps: 1500 } })
  })
  it('refuses creating a plan revision pinned to the VAT policy', async () => {
    const stored = async () => (await pool.query('SELECT count(*)::int AS n FROM plan_revisions WHERE policy_revision_id=$1', [VAT_POLICY])).rows[0].n
    const before = await stored()
    const r = await api('POST', '/plans', planBody({ policy_revision_id: VAT_POLICY }))
    expect(r.status).toBe(422)
    expect(r.body).toMatchObject({ code: VAT_POLICY_UNSUPPORTED, field: 'policy_revision_id' })
    expect(await stored()).toBe(before)
  })
  it('refuses editing a plan revision onto the VAT policy and leaves it unchanged', async () => {
    const created = await api('POST', '/plans', planBody())
    const edited = await api('PATCH', `/plans/${created.body.id}`, { ...planBody({ policy_revision_id: VAT_POLICY }), edit_revision: created.body.edit_revision, reason })
    expect(edited.status).toBe(422)
    expect(edited.body).toMatchObject({ code: VAT_POLICY_UNSUPPORTED, field: 'policy_revision_id' })
    expect((await api('GET', `/plans/${created.body.id}`)).body.policy_revision_id).toBe(NONE_POLICY)
  })
  it('refuses validating and publishing a stored revision pinned to the VAT policy', async () => {
    const draft = await storedVatRevision('draft')
    const validated = await api('POST', `/plans/${draft.id}/validate`, { edit_revision: draft.edit_revision, reason })
    expect(validated.status).toBe(422)
    expect(validated.body.issues).toContainEqual({ code: VAT_POLICY_UNSUPPORTED, field: 'policy_revision_id' })
    const ready = await storedVatRevision('validated')
    const published = await api('POST', `/plans/${ready.id}/publish`, { edit_revision: ready.edit_revision, reason })
    expect(published.status).toBe(422)
    expect(published.body.issues).toContainEqual({ code: VAT_POLICY_UNSUPPORTED, field: 'policy_revision_id' })
    expect((await pool.query('SELECT status FROM plan_revisions WHERE id=$1', [ready.id])).rows[0].status).toBe('validated')
  })
  it('refuses restoring a stored sellable revision pinned to the VAT policy', async () => {
    const live = await storedVatRevision('published')
    const withdrawn = await api('POST', `/plans/${live.id}/withdraw`, { edit_revision: live.edit_revision, reason })
    expect(withdrawn.status).toBe(200)
    const restored = await api('POST', `/plans/${live.id}/restore`, { edit_revision: withdrawn.body.edit_revision, reason })
    expect(restored.status).toBe(422)
    expect(restored.body.issues).toContainEqual({ code: VAT_POLICY_UNSUPPORTED, field: 'policy_revision_id' })
  })
  it('refuses to quote a stored sellable revision pinned to the VAT policy, for a preview and for a customer', async () => {
    const live = await storedVatRevision('published')
    await expect(previewQuote(pool, quoteRequest(live.id))).rejects.toMatchObject({ status: 422, code: VAT_POLICY_UNSUPPORTED })
    const id = await customer()
    await expect(createQuoteForCustomer(pool, { customer_id: id, request: quoteRequest(live.id) })).rejects.toMatchObject({ status: 422, code: VAT_POLICY_UNSUPPORTED })
    expect((await pool.query('SELECT count(*)::int AS n FROM commercial_quotes WHERE customer_id=$1', [id])).rows[0].n).toBe(0)
  })
  it('closes the signup offer and public pricing for a stored sellable revision pinned to the VAT policy', async () => {
    const live = await storedVatRevision('published', { trial_days: 14 })
    await expect(loadPublicPlanOffer(pool, live.plan_id, { requireTrial: true })).rejects.toMatchObject({ status: 503, code: 'unavailable' })
    await expect(loadPublicPlanOffer(pool, live.plan_id, { requireTrial: false })).rejects.toMatchObject({ status: 503, code: 'unavailable' })
  })
  it('still offers a public plan on the none policy', async () => {
    const created = await api('POST', '/plans', planBody({ trial_days: 14 }))
    const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason })
    const published = await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason })
    expect(published.status).toBe(200)
    const offer = await loadPublicPlanOffer(pool, published.body.plan_id, { requireTrial: true })
    expect(offer.policy.tax).toEqual({ kind: 'none' })
  })
  it('still quotes a plan on the none policy with no tax line', async () => {
    const created = await api('POST', '/plans', planBody())
    const validated = await api('POST', `/plans/${created.body.id}/validate`, { edit_revision: 1, reason })
    const published = await api('POST', `/plans/${created.body.id}/publish`, { edit_revision: validated.body.edit_revision, reason })
    expect(published.status).toBe(200)
    const quote = await previewQuote(pool, quoteRequest(created.body.id))
    expect(quote.lines.some(l => l.kind === 'tax')).toBe(false)
    expect(quote.due_now.minor).toBe(10000)
  })
})

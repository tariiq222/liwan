import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Pool } from 'pg'
import { randomUUID, createHash } from 'node:crypto'
import { readFile } from 'node:fs/promises'
import { url, setup, client } from './commercial-helpers.js'

const suite = url ? describe : describe.skip
suite('default bundles for a catalog release', () => {
  const pool = new Pool({ connectionString: url, max: 5 })
  const api = client(pool)
  const reason = 'Seed the default bundle set'
  // The engine fixture sells every application, some of which have no seed price: only the priced ones get a default bundle.
  const PRICED = ['crm', 'inbox', 'people', 'finance', 'projects']
  let release: any
  beforeAll(async () => {
    const { version } = await setup(pool)
    release = (await api('POST', '/catalog/releases', { catalog_version: version, reason })).body
  })
  afterAll(async () => { await pool.end() })

  it('publishes one bundle per sellable application and lists them on a new LiwanOS plan revision, once', async () => {
    const apps = release.applications.filter((a: any) => a.sellable && PRICED.includes(a.id))
    expect(apps.length).toBeGreaterThan(0)
    const first = await api('POST', `/catalog/releases/${release.id}/default-bundles`, { reason })
    expect(first.status).toBe(200)
    expect(first.body.bundles).toHaveLength(apps.length)
    expect(first.body.created).toHaveLength(apps.length)
    expect(first.body.plan_created).toBe(true)
    const plan = (await pool.query('SELECT status,available,optional_bundle_revision_ids FROM plan_revisions WHERE id=$1', [first.body.plan_revision_id])).rows[0]
    expect(plan).toMatchObject({ status: 'published', available: true })
    expect([...plan.optional_bundle_revision_ids].sort()).toEqual([...first.body.bundles].sort())
    const bundles = (await pool.query("SELECT status,available,prices FROM bundle_revisions WHERE id = ANY($1::uuid[])", [first.body.bundles])).rows
    expect(bundles.every(b => b.status === 'published' && b.available && b.prices.length === 2)).toBe(true)
    const again = await api('POST', `/catalog/releases/${release.id}/default-bundles`, { reason })
    expect(again.status).toBe(200)
    expect(again.body).toMatchObject({ created: [], plan_created: false, plan_revision_id: first.body.plan_revision_id })
    expect([...again.body.bundles].sort()).toEqual([...first.body.bundles].sort())
  })
  it('skips a sellable application that has no seed price and still seeds the priced ones', async () => {
    const unpriced = release.applications.filter((a: any) => a.sellable && !PRICED.includes(a.id)).map((a: any) => a.id)
    expect(unpriced.length).toBeGreaterThan(0)
    const seeded = await api('POST', `/catalog/releases/${release.id}/default-bundles`, { reason })
    expect(seeded.status, JSON.stringify(seeded.body)).toBe(200)
    const apps = (await pool.query('SELECT selections FROM bundle_revisions WHERE id = ANY($1::uuid[])', [seeded.body.bundles])).rows.map(b => b.selections[0].app_id)
    expect(apps.every((id: string) => PRICED.includes(id))).toBe(true)
    for (const id of unpriced) expect(apps).not.toContain(id)
    const stored = (await pool.query('SELECT selections FROM bundle_revisions WHERE catalog_release_id=$1', [release.id])).rows.map(b => b.selections[0].app_id)
    for (const id of unpriced) expect(stored).not.toContain(id)
  })
  it('keeps a manual add-on for an unpriced application on the plan when seeding publishes a new plan revision', async () => {
    const PLAN = '00000000-0000-4000-8000-0000000000b1'
    const app = release.applications.find((a: any) => a.sellable && !PRICED.includes(a.id))
    const feature = app.features.find((f: any) => f.kind === 'boolean' && f.selectable).key
    const money = (minor: number) => ({ currency: 'SAR', exponent: 2, minor })
    const monthly = { unit: 'month', count: 1 }
    const seeded = await api('POST', `/catalog/releases/${release.id}/default-bundles`, { reason })
    expect(seeded.status, JSON.stringify(seeded.body)).toBe(200)
    // The vendor creates the add-on of an unpriced application by hand and lists it on a new plan revision.
    const draft = (await api('POST', '/bundles', { name: 'Manual add-on', description: 'd', audience: { kind: 'public' }, catalog_release_id: release.id,
      selections: [{ app_id: app.id, feature_keys: [feature] }], domain_limits: {}, prices: [{ cadence: monthly, amount: money(5000) }, { cadence: { unit: 'year', count: 1 }, amount: money(50000) }] })).body
    const validated = await api('POST', `/bundles/${draft.id}/validate`, { edit_revision: draft.edit_revision, reason })
    expect((await api('POST', `/bundles/${draft.id}/publish`, { edit_revision: validated.body.edit_revision, reason })).status).toBe(200)
    const live = async () => (await pool.query("SELECT * FROM plan_revisions WHERE plan_id=$1 AND status='published' AND available ORDER BY version DESC LIMIT 1", [PLAN])).rows[0]
    const before = await live()
    const next = (await api('POST', `/plans/${before.id}/revisions`, { edit_revision: before.edit_revision, reason })).body
    const fields = ['name', 'audience', 'term_months', 'currency', 'prices', 'platform_limits', 'included_bundle_revision_ids', 'included_extra_branches', 'extra_branch_prices', 'extra_branches_limit', 'included_users', 'included_storage_mb', 'storage_step_mb', 'storage_step_threshold_mb', 'storage_large_step_mb', 'user_prices', 'storage_prices', 'policy_revision_id', 'trial_days', 'grace_days', 'auto_suspend', 'auto_renew_allowed']
    const body = { ...Object.fromEntries(fields.map(k => [k, next[k]])), optional_bundle_revision_ids: [...before.optional_bundle_revision_ids, draft.id], reason }
    const edited = await api('PATCH', `/plans/${next.id}`, { ...body, edit_revision: next.edit_revision })
    expect(edited.status, JSON.stringify(edited.body)).toBe(200)
    const planValidated = await api('POST', `/plans/${next.id}/validate`, { edit_revision: edited.body.edit_revision, reason })
    expect(planValidated.status, JSON.stringify(planValidated.body)).toBe(200)
    expect((await api('POST', `/plans/${next.id}/publish`, { edit_revision: planValidated.body.edit_revision, reason })).status).toBe(200)
    expect((await live()).optional_bundle_revision_ids).toContain(draft.id)
    // Withdrawing a seeded bundle makes the next seeding publish a fresh plan revision.
    const withdrawn = (await pool.query('SELECT id,edit_revision FROM bundle_revisions WHERE id = ANY($1::uuid[])', [seeded.body.bundles])).rows[0]
    expect((await api('POST', `/bundles/${withdrawn.id}/withdraw`, { edit_revision: withdrawn.edit_revision, reason })).status).toBe(200)
    const again = await api('POST', `/catalog/releases/${release.id}/default-bundles`, { reason })
    expect(again.status, JSON.stringify(again.body)).toBe(200)
    expect(again.body.plan_created).toBe(true)
    const listed = (await live()).optional_bundle_revision_ids
    expect(listed).toContain(draft.id)
    expect(listed).not.toContain(withdrawn.id)
    for (const id of again.body.bundles) expect(listed).toContain(id)
    expect(new Set(listed).size).toBe(listed.length)
  })
  it('starts every platform limit the release adds (the AI limits) unlimited, except the free assistant budget at its catalog ceiling, on the new plan revision', async () => {
    const raw = await readFile(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url))
    const version = `commercial-${randomUUID()}`
    await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)", [randomUUID(), version, JSON.parse(raw.toString()), createHash('sha256').update(raw).digest('hex')])
    const platform = (await api('POST', '/catalog/releases', { catalog_version: version, reason })).body
    const seeded = await api('POST', `/catalog/releases/${platform.id}/default-bundles`, { reason })
    expect(seeded.status, JSON.stringify(seeded.body)).toBe(200)
    const plan = (await pool.query('SELECT platform_limits FROM plan_revisions WHERE id=$1', [seeded.body.plan_revision_id])).rows[0]
    // The ceiling is the catalog's own value (100, owner decision 2026-11-06) and must match the seeded LiwanOS plan,
    // which carries 100; a higher default would quietly grant every customer a bigger budget than the plan sells.
    expect(plan.platform_limits).toEqual({ 'ai.messages.monthly': null, 'ai.tool_calls.per_run': null, 'ai.tokens.monthly': null, 'ai.assist.monthly': 100, 'ai.output_tokens.per_run': null })
  })
  it('drops the limits a newer release no longer declares when it seeds after a plan seeded from the previous release', async () => {
    const publish = async (text: string) => {
      const version = `commercial-${randomUUID()}`
      await pool.query("INSERT INTO catalog_entries(id,version,status,solution,source_sha256) VALUES($1,$2,'published',$3,$4)", [randomUUID(), version, JSON.parse(text), createHash('sha256').update(text).digest('hex')])
      return (await api('POST', '/catalog/releases', { catalog_version: version, reason })).body
    }
    const raw = (await readFile(new URL('../../../../deploy/catalog/solutions/platform_v5.json', import.meta.url))).toString()
    // The preceding release still names the budget `ai.setup.monthly`.
    const before = await publish(raw.replace('limit:ai.assist.monthly:100', 'limit:ai.setup.monthly'))
    const first = await api('POST', `/catalog/releases/${before.id}/default-bundles`, { reason })
    expect(first.status, JSON.stringify(first.body)).toBe(200)
    const limitsOf = async (id: string) => (await pool.query('SELECT platform_limits FROM plan_revisions WHERE id=$1', [id])).rows[0].platform_limits
    expect(Object.keys(await limitsOf(first.body.plan_revision_id))).toContain('ai.setup.monthly')
    const after = await publish(raw)
    const second = await api('POST', `/catalog/releases/${after.id}/default-bundles`, { reason })
    expect(second.status, JSON.stringify(second.body)).toBe(200)
    const limits = await limitsOf(second.body.plan_revision_id)
    expect(limits).not.toHaveProperty('ai.setup.monthly')
    expect(limits['ai.assist.monthly']).toBe(100)
    // A limit the plan already set is kept as the owner left it.
    expect(limits).toHaveProperty('ai.messages.monthly')
  })
  it('needs both catalog and pricing rights and a reason, and answers 404 for an unknown release', async () => {
    const catalogOnly = client(pool, ['vendor.read', 'vendor.catalog.manage'])
    expect((await catalogOnly('POST', `/catalog/releases/${release.id}/default-bundles`, { reason })).status).toBe(403)
    expect((await api('POST', `/catalog/releases/${release.id}/default-bundles`, { reason: 'x' })).status).toBe(422)
    expect((await api('POST', '/catalog/releases/00000000-0000-4000-8000-00000000dead/default-bundles', { reason })).status).toBe(404)
    expect((await api('GET', `/catalog/releases/${release.id}/default-bundles`)).status).toBe(404)
  })
})

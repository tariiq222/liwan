import { randomUUID } from 'node:crypto'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'
import { mkdtemp, readFile, readdir, rm, stat } from 'node:fs/promises'
import os from 'node:os'
import path from 'node:path'
import { Client, Pool } from 'pg'
import { runCli } from '../billing-archive/cli.js'
import { exportArchive } from '../billing-archive/export.js'
import { hashFile, listFiles } from '../billing-archive/manifest.js'
import { SCHEMA_VERSION } from '../billing-archive/registry.js'
import { verifyAgainstLive, verifyArchive } from '../billing-archive/verify.js'
import { createFixtureDb, hasDatabase, ID, INTENT_REF, RECEIPT_BYTES, SECRETS, TOKEN_BOX, WITHHELD_NAMES, type FixtureDb } from './billing-archive-fixtures.js'

vi.setConfig({ testTimeout: 60_000 })

const suite = hasDatabase ? describe : describe.skip
suite('billing archive export', () => {
  let fx: FixtureDb
  let scratch: string
  let counter = 0
  const target = () => path.join(scratch, `archive-${++counter}`)
  const lines = async (dir: string, table: string) => (await readFile(path.join(dir, 'tables', `${table}.ndjson`), 'utf8')).split('\n').filter(Boolean).map(l => JSON.parse(l) as Record<string, any>)
  /** A session that sees what the archive's migrations hide: no triggers, no foreign keys. */
  const superClient = async () => { const c = new Client({ connectionString: fx.url }); await c.connect(); await c.query("SET session_replication_role = 'replica'"); return c }

  /** One statement as the owner with triggers off (the archive's tables refuse deletes and updates). */
  const asOwner = async (sql: string, params: unknown[] = []) => { const c = await superClient(); try { await c.query(sql, params) } finally { await c.end() } }

  beforeAll(async () => { fx = await createFixtureDb('exp'); scratch = await mkdtemp(path.join(os.tmpdir(), 'billing-archive-test-')) })
  afterAll(async () => { await fx?.cleanup(); if (scratch) await rm(scratch, { recursive: true, force: true }) })

  it('exports as the read-only role, and the archive verifies and matches the live database', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target(), label: 'test' })
    const result = await verifyArchive(dir)
    expect(result.failures).toEqual([])
    expect(await verifyAgainstLive(dir, fx.readerUrl)).toEqual([])
    expect(manifest.source.label).toBe('test')
    expect(manifest.source.schema_version).toBe(SCHEMA_VERSION)
    expect(manifest.tables.invoices!.archived_rows).toBe(5)
    expect(manifest.totals.receipts).toBe(1)
    // the file layout of the spec
    expect((await readdir(dir)).sort()).toEqual(['README.txt', 'SHA256SUMS', 'index.html', 'index.txt', 'manifest.json', 'receipts', 'schema.json', 'tables'])
    // owner only: no group or other permission bit on the folder, its sub-folders or any file
    for (const entry of ['', 'tables', 'receipts', ...await listFiles(dir)]) expect((await stat(path.join(dir, entry))).mode & 0o077, entry).toBe(0)
  })

  it('excludes structured demo quote details and registration identity from every exported file', async () => {
    const requestId = randomUUID()
    const personal = ['Demo Archive Visitor', 'Demo Archive Company', 'demo-archive@example.test', '+966599999991', 'Demo Quote Company', 'Demo Quote Activity', 'Alternate Demo Contact', '+966599999992']
    await fx.pool.query(`INSERT INTO demo_requests(id,email_key,name,company,email,mobile,lang)
      VALUES($1,$2,$3,$4,$5,$6,'ar')`, [requestId, Buffer.alloc(32, 7), ...personal.slice(0, 4)])
    try {
      await fx.pool.query(`INSERT INTO demo_quotes(id,request_id,structured,company,activity,contact,contact_name,contact_mobile)
        VALUES($1,$2,true,$3,$4,'alternate',$5,$6)`, [randomUUID(), requestId, ...personal.slice(4)])
      const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
      expect(manifest.tables).not.toHaveProperty('demo_quotes')
      expect(manifest.tables).not.toHaveProperty('demo_requests')
      for (const file of await listFiles(dir)) {
        expect(file).not.toMatch(/^tables\/demo_/)
        const text = await readFile(path.join(dir, file), 'utf8')
        for (const value of personal) expect(text, `${file} exports demo personal data`).not.toContain(value)
      }
      expect((await verifyArchive(dir)).failures).toEqual([])
    } finally { await fx.pool.query('DELETE FROM demo_requests WHERE id=$1', [requestId]) }
  })

  it('prints the manifest hash, one line per anomaly kind and a count of null references, never each of them', async () => {
    const out: string[] = []
    const stdout = vi.spyOn(process.stdout, 'write').mockImplementation(((chunk: string) => { out.push(String(chunk)); return true }) as never)
    let code: number
    const dir = target()
    try { code = await runCli(['export', '--out', dir], { BILLING_ARCHIVE_DATABASE_URL: fx.readerUrl }) } finally { stdout.mockRestore() }
    const text = out.join('')
    expect(code).toBe(0)
    expect(text).toContain(`manifest_sha256: ${(await hashFile(path.join(dir, 'manifest.json'))).sha256}`)
    expect(text).toMatch(/^manifest_sha256: [0-9a-f]{64}$/m)
    expect(text).toMatch(/null references: \d+ column\(s\), \d+ value\(s\)/)
    expect(text).not.toContain('null_reference')
    expect(text.split('\n').filter(line => line.startsWith('anomaly '))).toHaveLength(0)
    expect((await verifyArchive(dir)).failures).toEqual([])
  })

  it('leaves the draft invoice and everything that belongs to it out, and counts them', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    for (const table of ['invoices', 'invoice_lines', 'payment_attempts', 'payment_events', 'payment_receipts']) {
      const text = await readFile(path.join(dir, 'tables', `${table}.ndjson`), 'utf8')
      for (const id of [ID.invoiceDraft, ID.attemptDraft, ID.eventDraft, ID.receiptDraft]) expect(text, `${table} ${id}`).not.toContain(`"id":"${id}"`)
    }
    expect(manifest.tables.invoices!.excluded_rows).toEqual({ draft_invoice: 1 })
    expect(manifest.tables.invoice_lines!.excluded_rows).toEqual({ draft_invoice: 2 })
    expect(manifest.tables.payment_attempts!.excluded_rows).toEqual({ draft_invoice: 1 })
    expect(manifest.tables.payment_events!.excluded_rows).toEqual({ draft_invoice: 1 })
    expect(manifest.tables.payment_receipts!.excluded_rows).toEqual({ draft_invoice: 1 })
    expect(manifest.exclusions.find(e => e.table === 'invoices')).toMatchObject({ reason: 'draft_invoice', count: 1, ids: [ID.invoiceDraft] })
    expect(manifest.tables.plan_revisions!.excluded_rows).toEqual({ draft_revision: 1 })
    expect(manifest.tables.commercial_outbox!.excluded_rows).toEqual({ outbox_kind_not_billing: 2 })
    expect(manifest.tables.audit_events!.excluded_rows).toEqual({ not_billing_action: 1 })
    // voided, credit_pending and unpaid issued invoices are archived
    expect((await lines(dir, 'invoices')).map(r => r.status).sort()).toEqual(['credit_pending', 'issued', 'issued', 'paid', 'void'])
  })

  it('carries no withheld column name and no fixture secret in any data file', async () => {
    const { dir } = await exportArchive({ url: fx.readerUrl, out: target() })
    const secrets = [...Object.values(SECRETS), TOKEN_BOX.toString('base64'), TOKEN_BOX.toString('hex'), 'FIXTURE_SEALED_TOKEN_BODY']
    for (const file of await listFiles(dir)) {
      if (file === 'manifest.json' || file === 'schema.json') continue
      const text = (await readFile(path.join(dir, file))).toString('latin1')
      for (const name of WITHHELD_NAMES) expect(text, `${file} names ${name}`).not.toContain(name)
      for (const secret of secrets) expect(text, `${file} holds a secret`).not.toContain(secret)
    }
    // the manifest and schema.json name the withheld columns, with reasons, and hold no secret value either
    const manifestText = await readFile(path.join(dir, 'manifest.json'), 'utf8') + await readFile(path.join(dir, 'schema.json'), 'utf8')
    for (const secret of secrets) expect(manifestText).not.toContain(secret)
    expect(manifestText).toContain('callback_secret')
    expect(JSON.parse(await readFile(path.join(dir, 'manifest.json'), 'utf8')).tables.payment_attempts.columns_excluded.map((c: any) => c.column)).toContain('callback_secret')
  })

  it('writes the same data checksum for two exports of the same state', async () => {
    const first = await exportArchive({ url: fx.readerUrl, out: target() })
    const second = await exportArchive({ url: fx.readerUrl, out: target() })
    expect(second.manifest.data_checksum).toBe(first.manifest.data_checksum)
    expect(second.manifest.files).toEqual(first.manifest.files)
  })

  it('keeps big numbers, microseconds, orphans and both seller sources as the source has them', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    const invoices = new Map((await lines(dir, 'invoices')).map(r => [r.id, r]))
    expect(invoices.get(ID.invoiceVoid)!.total_minor).toBe('9007199254740993')
    expect(invoices.get(ID.invoicePaid)!.issued_at).toBe('2026-12-01T09:00:00.123456Z')
    expect(invoices.get(ID.invoicePaid)!.seller_source).toBe('invoice')
    expect(invoices.get(ID.invoiceOpen)!.seller).toBeNull()
    expect(invoices.get(ID.invoiceOpen)!.seller_source).toBe('billing_settings_at_export')
    expect(invoices.get(ID.invoiceOpen)!.seller_resolved.legal_name_en).toBe('Fixture Seller Co')
    expect((await lines(dir, 'orders')).map(r => r.id)).toContain(ID.orderNoInvoice)
    expect((await lines(dir, 'payment_events')).find(r => r.id === ID.eventUnbound)!.attempt_id).toBeNull()
    // a NULL parent is data, counted in its own section; anomalies hold real problems only
    expect(manifest.null_references['payment_events.attempt_id']).toBe(1)
    expect(Object.keys(manifest.null_references)).toEqual([...Object.keys(manifest.null_references)].sort())
    expect(manifest.anomalies.map(a => a.kind)).not.toContain('null_reference')
    expect(manifest.anomalies.filter(a => a.kind === 'unresolved_reference')).toEqual([])
    expect(manifest.invoice_numbers.years['2026']).toEqual({ count: 4, min: '1', max: '5' })
    // one global sequence: 3 is missing inside 2026 and 6-8 across the year boundary (the sequence is at 9)
    expect(manifest.invoice_numbers.range).toEqual({ to: '9', sequence_last_issued: '9' })
    expect(manifest.invoice_numbers.missing).toEqual({ count: 4, ranges: ['3', '6-8'], truncated: false })
    expect((await lines(dir, 'payment_attempts')).find(r => r.id === ID.attemptLive)!.provider_intent_ref).toBe(INTENT_REF)
    expect((await lines(dir, 'invoice_number_seq'))[0]).toEqual({ last_value: '9', is_called: true })
    // minor-unit sums run on BigInt and tie to the lines
    expect(manifest.control_totals.invoice_line_mismatches).toEqual([])
    expect(manifest.control_totals.invoices.find(g => g.status === 'void')).toMatchObject({ total_minor: '9007199254740993', count: 1 })
  })

  it('reports the numbers between the highest invoice and the last value of the sequence as missing', async () => {
    await asOwner("SELECT setval('invoice_number_seq', 12, true)")
    try {
      const { manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
      expect(manifest.invoice_numbers.range).toEqual({ to: '12', sequence_last_issued: '12' })
      expect(manifest.invoice_numbers.missing).toEqual({ count: 7, ranges: ['3', '6-8', '10-12'], truncated: false })
    } finally { await asOwner("SELECT setval('invoice_number_seq', 9, true)") }
  })

  it('writes receipts as files checked against their rows, and counts the deleted one', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    expect(await readFile(path.join(dir, 'receipts', `${ID.receipt}.pdf`))).toEqual(RECEIPT_BYTES)
    const rows = new Map((await lines(dir, 'payment_receipts')).map(r => [r.id, r]))
    expect(rows.get(ID.receipt)!.file).toBe(`receipts/${ID.receipt}.pdf`)
    expect(rows.get(ID.receiptDeleted)!.file).toBeNull()
    expect(manifest.exclusions.find(e => e.reason === 'content_deleted')).toMatchObject({ table: 'payment_receipts', count: 1, ids: [ID.receiptDeleted] })
    expect(await readdir(path.join(dir, 'receipts'))).toEqual([`${ID.receipt}.pdf`])
  })

  it('drops the error and token of an outbox payload and the operator detail of an audit row, and counts them', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    const outbox = new Map((await lines(dir, 'commercial_outbox')).map(r => [r.id, r]))
    expect(outbox.get(ID.outboxRefund)!.payload).toEqual({ order_id: ID.orderPaid, attempt_id: ID.attemptLive, automatic: true, had_error: true })
    expect([...outbox.keys()].sort()).toEqual([ID.outboxIntervention, ID.outboxRefund].sort())
    const audit = new Map((await lines(dir, 'audit_events')).map(r => [r.id, r]))
    expect(audit.get(ID.auditMetadata)!.metadata).toEqual({ attempt_id: ID.attemptLive })
    expect(audit.get(ID.auditSettings)!.metadata.after.refund_window_days).toBe(30)
    expect(audit.get(ID.auditStep)!.changes.size_bytes.to).toBe(RECEIPT_BYTES.length)
    expect(audit.has(ID.auditOther)).toBe(false)
    expect(manifest.redactions).toEqual(expect.arrayContaining([{ table: 'audit_events', column: 'metadata', key: 'operator_note', count: 1 }, { table: 'commercial_outbox', column: 'payload', key: 'error', count: 1 }]))
  })

  it('archives who was fed by which source and when, and the packs the billing source credited', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    expect((await lines(dir, 'entitlement_state')).map(r => [r.control_tenant_id, r.source])).toEqual([[ID.tenant, 'billing'], [ID.sourceTenant, 'billing_source']])
    expect((await lines(dir, 'entitlement_source_switches'))[0]).toMatchObject({ id: ID.sourceSwitch, from_source: 'manual', to_source: 'billing_source', actor: 'cli:fixture' })
    expect((await lines(dir, 'billing_source_activations')).map(r => [r.id, r.subscription_id, r.valid_until, r.end_cause])).toEqual([[ID.activationAutomatic, '41', null, null], [ID.activationManual, '41', '2026-12-31', 'superseded']])
    expect((await lines(dir, 'billing_source_pack_credits')).map(r => [r.invoice_id, r.line_no, r.state, r.quantity, r.amount])).toEqual([
      ['900', 0, 'held', '1', null], ['900', 1, 'unmapped', '1.5', null], ['7781', 0, 'credited', '2', '9007199254740993'], ['7781', 1, 'credited', '1', '10240']])
    expect(manifest.control_totals.pack_credits).toEqual([
      { kind: 'ai', state: 'credited', count: 1, amount: '9007199254740993' }, { kind: 'ai', state: 'held', count: 1, amount: '0' },
      { kind: 'null', state: 'unmapped', count: 1, amount: '0' }, { kind: 'storage', state: 'credited', count: 1, amount: '10240' }])
    expect((await lines(dir, 'billing_source_issues')).map(r => r.detail)).toEqual([{ code: 'tenant_unreachable' }, { from: '206', to: '208' },
      { hold: 'compile_refused', code: 'module_requirement_missing', app: 'people', feature: 'fieldwork.routes', needs: 'fieldwork.maps' }, { fields: ['admin.login'] }])
    const audit = new Map((await lines(dir, 'audit_events')).map(r => [r.id, r]))
    expect(audit.get(ID.auditGrant)!.metadata).toEqual({ apps: ['crm'], digest: 'f'.repeat(64), replaced: 'billing', release_id: ID.sourceRelease, lifted_non_payment: true, ended_trial_ends_at: '2026-12-30T09:00:00.000Z' })
    expect(audit.get(ID.auditAdopted)!.metadata).toEqual({ subscription_id: '41', from_source: 'manual' })
    expect(audit.get(ID.auditSuspended)!.metadata).toEqual({ source: 'billing_source' })
    expect(audit.get(ID.auditActivated)!.metadata).toEqual({ valid_until: '2026-12-31' })
  })

  it('keeps the billing facts of a Liwan snapshot and strips its portal link, its administrator and its contact data', async () => {
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    const rows = await lines(dir, 'billing_source_subscriptions')
    expect(rows.map(r => r.subscription_id)).toEqual(['5', '41'])
    const versions = (await lines(dir, 'schema_migrations')).map(r => r.version as number)
    expect(versions).toEqual([...versions].sort((x, y) => x - y))
    expect(rows[0]).toMatchObject({ status: 'founding', hold: 'unbound', control_tenant_id: null })
    expect(rows[1]).toMatchObject({ status: 'active', external_ref: 'ref-41', customer_ref: 'customer-7', control_tenant_id: ID.sourceTenant })
    expect(rows[1]!.snapshot).toEqual({ id: 41, revision: 3, external_ref: 'ref-41', customer: { id: 7, external_ref: 'customer-7' },
      company_profile: { name: 'Fixture Source Co', legal_name: 'Fixture Source LLC', tax_number: '300000000000003', commercial_registration: '1010000001' },
      lines: [{ product_code: 'APP-CRM', quantity: 1, free_until: null, options: ['crm.import'] }, { product_code: 'USERS', quantity: 5, free_until: '2027-01-31' }],
      cycle: 'yearly', status: 'active', founding_ends_on: null, renewal_date: '2027-12-01', covered_until: '2027-11-30', delivery_state: 'delivered', workspace_slug: 'fixture-source', updated_at: '2026-12-22T09:00:00.000Z' })
    expect(rows[1]).toMatchObject({ founding_mode: 'by_hand', erased_at: null })
    // the delivery the instance was told of, without the workspace host; the usage report is telemetry
    expect((await lines(dir, 'billing_source_writebacks')).map(r => [r.subscription_id, r.kind, r.body])).toEqual([['41', 'delivery', { state: 'delivered' }]])
    expect(manifest.tables.billing_source_writebacks!.excluded_rows).toEqual({ usage_report: 1 })
  })

  it('does not call the release id of another source an unresolved subscription revision, and still follows billing\'s', async () => {
    const { manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
    expect(manifest.anomalies).toEqual([])
    await asOwner("UPDATE entitlement_releases SET source = 'billing' WHERE id = $1", [ID.sourceRelease])
    try {
      expect((await exportArchive({ url: fx.readerUrl, out: target() })).manifest.anomalies)
        .toEqual([{ kind: 'unresolved_reference', table: 'entitlement_releases', column: 'revision_id', count: 1, sample_ids: [ID.sourceRelease] }])
    } finally { await asOwner("UPDATE entitlement_releases SET source = 'billing_source' WHERE id = $1", [ID.sourceRelease]) }
  })

  it('archives founding delivery evidence and audits without exposing physical identity or request detail', async () => {
    const jobId = '00000000-0000-4000-8000-000000000901'
    const requestId = '00000000-0000-4000-8000-000000000902'
    const actions = ['subscription.billing_source_founding_retry_requested', 'subscription.billing_source_founding_retry_stopped',
      'subscription.billing_source_founding_retry_approved', 'subscription.billing_source_founding_retry_refused', 'billing_source.founding_confirmation_reconciled']
    const c = await superClient()
    const reader = new Pool({ connectionString: fx.readerUrl })
    const privateDetail = 'FIXTURE_FOUNDING_OPERATIONAL_DETAIL'
    try {
      await c.query(`INSERT INTO billing_source_founding_retries(job_id,request_id,subscription_id,source_revision,queued_fence,issuer,actor_uid,operator,reason,state,retry_before,requested_at,completed_at)
        VALUES($1,$2,41,3,7,'operator',0,$3,$3,'approved','2026-12-31T00:00:00Z','2026-12-29T00:00:00Z','2026-12-29T00:01:00Z')`, [jobId, requestId, privateDetail])
      await c.query(`INSERT INTO billing_source_founding_executions(job_id,subscription_id,source_revision,request_id,control_tenant_id,attempt_id,fence,payload_digest,founding_digest,database_name,filestore,host,state,closure_receipt_id,execution_id,generation,deadline_at,created_at,updated_at)
        SELECT $1,41,3,request_id,control_tenant_id,$2,7,$3,$4,'fixture_physical_db','fixture_physical_files','fixture-physical.example','closed',$5,$7,1,'2026-12-31T00:00:00Z','2026-12-29T00:00:00Z','2026-12-29T00:01:00Z'
        FROM shared_onboardings WHERE control_tenant_id=$6`,
      [jobId, '00000000-0000-4000-8000-000000000903', 'ab'.repeat(32), 'cd'.repeat(32), '00000000-0000-4000-8000-000000000904', ID.sourceTenant, '00000000-0000-4000-8000-000000000905'])
      for (let i = 0; i < actions.length; i++) await c.query(`INSERT INTO audit_events(id,actor,action,subject,reason,metadata)
        VALUES($1,'shared-worker',$2,$3,'fixture decision',$4)`,
      [`00000000-0000-4000-8000-${String(910 + i).padStart(12, '0')}`, actions[i], jobId,
        { subscription_id: '41', source_revision: 3, original_fence: 7, operator: privateDetail, binding: { host: 'fixture-physical.example' }, grant: { execution_id: requestId }, outcome: 'confirmed_held' }])
      const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target() })
      expect(await lines(dir, 'billing_source_founding_retries')).toEqual([{ subscription_id: '41', source_revision: '3', retry_before: '2026-12-31T00:00:00.000000Z', requested_at: '2026-12-29T00:00:00.000000Z', state: 'approved', completed_at: '2026-12-29T00:01:00.000000Z' }])
      expect(await lines(dir, 'billing_source_founding_executions')).toEqual([{ subscription_id: '41', source_revision: '3',
        request_id: (await c.query('SELECT request_id FROM shared_onboardings WHERE control_tenant_id=$1', [ID.sourceTenant])).rows[0].request_id,
        control_tenant_id: ID.sourceTenant, deadline_at: '2026-12-31T00:00:00.000000Z', state: 'closed', created_at: '2026-12-29T00:00:00.000000Z', updated_at: '2026-12-29T00:01:00.000000Z' }])
      const audits = (await lines(dir, 'audit_events')).filter(row => actions.includes(row.action))
      expect(audits).toHaveLength(5)
      for (const row of audits) expect(row).toMatchObject({ subject: null, reason: 'fixture decision', actor: 'shared-worker', metadata: { subscription_id: '41', outcome: 'confirmed_held' } })
      expect(manifest.redactions).toContainEqual({ table: 'audit_events', column: 'subject', key: 'host_job_id', count: 5 })
      expect(manifest.anomalies).toEqual([])
      expect((await verifyArchive(dir)).failures).toEqual([])
      expect(await verifyAgainstLive(dir, fx.readerUrl)).toEqual([])
      for (const table of ['billing_source_founding_retries', 'billing_source_founding_executions']) {
        expect(manifest.tables[table]!.columns_excluded.map(w => w.column)).toContain('job_id')
        await expect(reader.query(`SELECT job_id FROM ${table}`)).rejects.toMatchObject({ code: '42501' })
      }
      for (const file of await listFiles(dir)) {
        const text = (await readFile(path.join(dir, file))).toString('latin1')
        for (const secret of [jobId, requestId, privateDetail, 'fixture-physical.example', 'fixture_physical_db', 'fixture_physical_files', 'ab'.repeat(32), 'cd'.repeat(32)]) expect(text, `${file} holds founding detail`).not.toContain(secret)
      }
    } finally {
      await c.query('DELETE FROM audit_events WHERE action=ANY($1)', [actions])
      await c.query('DELETE FROM billing_source_founding_executions WHERE job_id=$1', [jobId])
      await c.query('DELETE FROM billing_source_founding_retries WHERE job_id=$1', [jobId])
      await c.end()
      await reader.end()
    }
  })

  it('compares equal after the workers only touched their bookkeeping, and names a changed subscription and credit by key', async () => {
    const { dir } = await exportArchive({ url: fx.readerUrl, out: target() })
    await asOwner("UPDATE billing_source_subscriptions SET evaluated_at = now(), delivery_attempts = 2, delivery_attempts_key = 'other'")
    await asOwner("UPDATE billing_source_writebacks SET attempts = 1, next_attempt_at = now(), last_error = 'timeout'")
    expect(await verifyAgainstLive(dir, fx.readerUrl)).toEqual([])
    await asOwner("UPDATE billing_source_subscriptions SET hold = 'delivery_failed', held_since = now() WHERE subscription_id = 41")
    await asOwner('UPDATE billing_source_pack_credits SET amount = 20480 WHERE invoice_id = 7781 AND line_no = 1')
    try {
      const differences = await verifyAgainstLive(dir, fx.readerUrl)
      expect(differences).toContain('billing_source_subscriptions: 1 row(s) changed since the archive: 41')
      expect(differences).toContain('billing_source_pack_credits: 1 row(s) changed since the archive: 7781/1')
    } finally {
      await asOwner('UPDATE billing_source_subscriptions SET hold = NULL, held_since = NULL WHERE subscription_id = 41')
      await asOwner('UPDATE billing_source_pack_credits SET amount = 10240 WHERE invoice_id = 7781 AND line_no = 1')
    }
  })

  it('never reads the card token, not even to say whether it is there, whatever role exports', async () => {
    const seen: string[] = []
    const asReader = await exportArchive({ url: fx.readerUrl, out: target(), hook: sql => { seen.push(sql) } })
    expect(seen.filter(sql => sql.includes('provider_token'))).toEqual([])
    const row = (await lines(asReader.dir, 'payment_methods'))[0]!
    expect(Object.keys(row)).not.toContain('token_present')
    expect(row).toMatchObject({ status: 'active', removed_at: null })
    expect(asReader.manifest.anomalies).toEqual([])
    expect(await readFile(path.join(asReader.dir, 'README.txt'), 'utf8')).not.toContain('only whether')
    const asOwner = await exportArchive({ url: fx.url, out: target() })
    expect(asOwner.manifest.data_checksum).toBe(asReader.manifest.data_checksum)
  })

  it('cannot write, and cannot read a withheld column, with the role it exports as', async () => {
    const pool = new Pool({ connectionString: fx.readerUrl })
    try {
      await expect(pool.query("INSERT INTO schema_migrations(version) VALUES(500)")).rejects.toMatchObject({ code: '42501' })
      await expect(pool.query('SELECT provider_token FROM payment_methods')).rejects.toMatchObject({ code: '42501' })
      await expect(pool.query('SELECT callback_secret FROM payment_attempts')).rejects.toMatchObject({ code: '42501' })
    } finally { await pool.end() }
  })

  it('opens the snapshot as its first statement, read only, repeatable read', async () => {
    const seen: string[] = []
    await exportArchive({ url: fx.readerUrl, out: target(), hook: sql => { seen.push(sql) } })
    expect(seen[0]).toBe('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
    expect(seen.slice(1, 7)).toEqual(["SET LOCAL TimeZone = 'UTC'", "SET LOCAL DateStyle = 'ISO'", "SET LOCAL IntervalStyle = 'iso_8601'", "SET LOCAL bytea_output = 'hex'", 'SET LOCAL extra_float_digits = 3', 'SET LOCAL statement_timeout = 0'])
    expect(seen.filter(sql => /^\s*(INSERT|UPDATE|DELETE|CREATE|ALTER|DROP)/i.test(sql))).toEqual([])
  })

  it('does not see a row another connection commits after the snapshot began', async () => {
    let armed = false, done = false
    const { dir, manifest } = await exportArchive({ url: fx.readerUrl, out: target(), hook: async sql => {
      if (sql.includes('pg_current_snapshot')) { armed = true; return }
      if (armed && !done) {
        done = true
        await fx.pool.query("INSERT INTO payment_events(id,provider,provider_event_id,status,amount_minor,currency,exponent,verified,confirmed,outcome) VALUES($1,'moyasar','evt_late','pending',1,'SAR',2,true,true,'accepted')", ['00000000-0000-4000-8000-0000000fffff'])
      }
    } })
    expect(done).toBe(true)
    expect((await lines(dir, 'payment_events')).map(r => r.id)).not.toContain('00000000-0000-4000-8000-0000000fffff')
    expect(manifest.tables.payment_events!.archived_rows).toBe(2)
    // and the live database now differs from the archive, which --against names
    expect((await verifyAgainstLive(dir, fx.readerUrl)).join('\n')).toContain('00000000-0000-4000-8000-0000000fffff')
    await asOwner("DELETE FROM payment_events WHERE provider_event_id = 'evt_late'")
  })

  it('refuses an existing folder and leaves no partial folder behind when it aborts', async () => {
    const out = target()
    await exportArchive({ url: fx.readerUrl, out })
    await expect(exportArchive({ url: fx.readerUrl, out })).rejects.toThrow(/already exists/)
    await fx.pool.query('CREATE TABLE zz_undeclared_export(id int)')
    const aborted = target()
    try { await expect(exportArchive({ url: fx.readerUrl, out: aborted })).rejects.toThrow(/undeclared relation: zz_undeclared_export/) } finally { await fx.pool.query('DROP TABLE zz_undeclared_export') }
    expect(await stat(aborted).then(() => true, () => false)).toBe(false)
    expect(await stat(`${aborted}.partial`).then(() => true, () => false)).toBe(false)
  })

  it('archives a catalog feature with its parent, and one that has none without the key', async () => {
    const { dir } = await exportArchive({ url: fx.readerUrl, out: target() })
    const [release] = await lines(dir, 'catalog_releases')
    const [root, module] = release!.applications[0].features
    expect(root).toMatchObject({ key: 'crm.enabled' })
    expect(root).not.toHaveProperty('parent')
    expect(module).toMatchObject({ key: 'crm.import', parent: 'crm.enabled' })
  })

  it('aborts on a key nobody allow-listed in a record JSON column, naming the path and not the value', async () => {
    const c = await superClient()
    try {
      await c.query(`UPDATE branch_quote_requests SET adds = '[{"name":"x","unlisted_note":"UNLISTED-VALUE"}]'`)
      const error = await exportArchive({ url: fx.readerUrl, out: target() }).catch(e => e as Error)
      expect(error).toBeInstanceOf(Error)
      expect((error as Error).message).toContain('unknown key unlisted_note in branch_quote_requests.adds')
      expect((error as Error).message).not.toContain('UNLISTED-VALUE')
    } finally { await c.query(`UPDATE branch_quote_requests SET adds = '[{"name":"Branch 2"}]'`); await c.end() }
  })

  it('aborts when a text value has the shape of a secret, naming table, column and key only', async () => {
    const c = await superClient()
    try {
      await c.query("UPDATE invoice_adjustments SET reason = 'refund via sk_live_FIXTUREKEY' WHERE id = $1", [ID.adjustmentCredit])
      const error = await exportArchive({ url: fx.readerUrl, out: target() }).catch(e => e as Error)
      expect((error as Error).message).toContain(`invoice_adjustments.reason (pk ${ID.adjustmentCredit})`)
      expect((error as Error).message).not.toContain('FIXTUREKEY')
    } finally { await c.query("UPDATE invoice_adjustments SET reason = 'fixture reason' WHERE id = $1", [ID.adjustmentCredit]); await c.end() }
  })

  it('aborts when a stored receipt no longer matches the digest of its row', async () => {
    const c = await superClient()
    try {
      await c.query('UPDATE payment_receipts SET content = $2 WHERE id = $1', [ID.receipt, Buffer.alloc(RECEIPT_BYTES.length, 1)])
      await expect(exportArchive({ url: fx.readerUrl, out: target() })).rejects.toThrow(new RegExp(`payment_receipts ${ID.receipt}: stored file does not match its sha256`))
    } finally { await c.query('UPDATE payment_receipts SET content = $2 WHERE id = $1', [ID.receipt, RECEIPT_BYTES]); await c.end() }
  })

  it('aborts on an audit action of a billing family the registry does not know', async () => {
    await fx.pool.query("INSERT INTO audit_events(id,actor,action,subject,reason) VALUES('00000000-0000-4000-8000-0000000eeee1','system','payment.brand_new_action','x','fixture')")
    try { await expect(exportArchive({ url: fx.readerUrl, out: target() })).rejects.toThrow(/payment\.brand_new_action/) } finally { await asOwner("DELETE FROM audit_events WHERE id = '00000000-0000-4000-8000-0000000eeee1'") }
  })

  it('aborts when the role cannot read what the archive needs', async () => {
    await fx.pool.query(`REVOKE SELECT (total_minor) ON invoices FROM ${fx.reader}`)
    try { await expect(exportArchive({ url: fx.readerUrl, out: target() })).rejects.toThrow(/the role cannot read: invoices\.total_minor/) } finally { await fx.pool.query(`GRANT SELECT (total_minor) ON invoices TO ${fx.reader}`) }
  })
})

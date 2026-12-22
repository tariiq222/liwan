import { Client } from 'pg'

/**
 * The test-data report of the billing archive tool (part D4a).
 *
 * It reads one snapshot of the control database and lists signals that point to real or test data. It never decides:
 * a person reads it and records the decision. It prints only counts, signal names and at most EXAMPLE_LIMIT record
 * ids per signal, never a name, email, reference or amount of a customer. It reads only archived columns.
 */

const EXAMPLE_LIMIT = 5
const STATEMENT_TIMEOUT = '300s'
/** Names and slugs that look like fixtures: a whole word test, demo, staging, dummy or sample, an example. host, a .test host. */
const TEST_LIKE_NAME = String.raw`(^|[^[:alpha:]])(test|demo|staging|dummy|sample)([^[:alpha:]]|$)|example\.|\.test([^[:alpha:]]|$)|تجريب`
const DATABASE_NAME_PATTERN = /(^|[^a-z])(test|scratch|demo|staging|dev|dummy|sample)([^a-z]|$)/i

type Strength = 'strong' | 'unknown' | 'weak'
type PointsTo = 'real' | 'test' | 'unclear'
type Signal = { name: string; strength: Strength; pointsTo: PointsTo; count: number; examples: string[] }

/** A signal that counts the rows of `from ... where`, listing the first ids by `idExpr`. */
type Probe = { name: string; strength: Strength; pointsTo: PointsTo; idExpr: string; from: string; where: string; params?: unknown[] }

const SUCCEEDED_BANK_TRANSFER = "provider = 'bank_transfer' AND status = 'succeeded'"
const NON_DRAFT = "status <> 'draft'"

function probes(goLive: string | null): Probe[] {
  return [
    { name: 'moyasar_live_succeeded_attempts', strength: 'strong', pointsTo: 'real', idExpr: 'id', from: 'payment_attempts', where: "provider = 'moyasar' AND mode = 'live' AND status = 'succeeded'" },
    { name: 'live_payment_methods', strength: 'strong', pointsTo: 'real', idExpr: 'id', from: 'payment_methods', where: "mode = 'live'" },
    { name: 'simulator_or_test_mode_attempts', strength: 'strong', pointsTo: 'test', idExpr: 'id', from: 'payment_attempts', where: "provider = 'simulator' OR mode IN ('test', 'simulator')" },
    { name: 'simulator_payment_events', strength: 'strong', pointsTo: 'test', idExpr: 'id', from: 'payment_events', where: "provider = 'simulator'" },
    { name: 'simulator_or_test_mode_payment_methods', strength: 'strong', pointsTo: 'test', idExpr: 'id', from: 'payment_methods', where: "provider = 'simulator' OR mode IN ('test', 'simulator')" },
    // Bank transfers always carry mode live, so a succeeded one says nothing about real money by itself.
    { name: 'bank_transfer_succeeded_attempts', strength: 'unknown', pointsTo: 'unclear', idExpr: 'id', from: 'payment_attempts', where: SUCCEEDED_BANK_TRANSFER },
    { name: 'bank_transfer_succeeded_with_review_state', strength: 'unknown', pointsTo: 'unclear', idExpr: 'id', from: 'payment_attempts', where: `${SUCCEEDED_BANK_TRANSFER} AND review_state IS NOT NULL` },
    { name: 'bank_transfer_succeeded_with_receipt', strength: 'unknown', pointsTo: 'unclear', idExpr: 'id', from: 'payment_attempts', where: `${SUCCEEDED_BANK_TRANSFER} AND receipt_id IS NOT NULL` },
    { name: 'issued_invoices_with_empty_seller', strength: 'weak', pointsTo: 'test', idExpr: 'id', from: 'invoices', where: `${NON_DRAFT} AND seller IS NULL` },
    { name: 'billing_settings_without_iban', strength: 'weak', pointsTo: 'test', idExpr: 'singleton::text', from: 'billing_settings', where: "bank_iban = ''" },
    { name: 'billing_settings_without_seller_name', strength: 'weak', pointsTo: 'test', idExpr: 'singleton::text', from: 'billing_settings', where: "seller_legal_name_ar = '' AND seller_legal_name_en = ''" },
    { name: 'test_like_customer_names', strength: 'weak', pointsTo: 'test', idExpr: 'id', from: 'customers', where: 'name ~* $1', params: [TEST_LIKE_NAME] },
    { name: 'test_like_tenant_names', strength: 'weak', pointsTo: 'test', idExpr: 'id', from: 'tenants', where: 'name ~* $1', params: [TEST_LIKE_NAME] },
    // The slug table has no id column, so the example is the customer it belongs to.
    { name: 'test_like_workspace_slugs', strength: 'weak', pointsTo: 'test', idExpr: 'customer_id', from: 'workspace_slugs', where: 'slug ~* $1', params: [TEST_LIKE_NAME] },
    ...(goLive ? [{ name: 'issued_invoices_before_go_live', strength: 'weak' as const, pointsTo: 'test' as const, idExpr: 'id', from: 'invoices', where: `${NON_DRAFT} AND issued_at < $1::date`, params: [goLive] }] : []),
    // Up to one currency unit: a real subscription is priced far above it, a smoke test is not.
    { name: 'issued_invoices_of_one_currency_unit_or_less', strength: 'weak', pointsTo: 'test', idExpr: 'id', from: 'invoices', where: `${NON_DRAFT} AND total_minor > 0 AND total_minor <= power(10, exponent)` },
    { name: 'issued_invoices_with_tax', strength: 'weak', pointsTo: 'real', idExpr: 'id', from: 'invoices', where: `${NON_DRAFT} AND tax_minor > 0` },
    // One digest on several receipts: the same file was uploaded again and again, as a fixture is.
    { name: 'receipts_sharing_a_digest', strength: 'weak', pointsTo: 'test', idExpr: 'id', from: 'payment_receipts', where: 'sha256 IN (SELECT sha256 FROM payment_receipts GROUP BY sha256 HAVING count(*) > 1)' },
  ]
}

async function probe(client: Client, p: Probe): Promise<Signal> {
  const { rows } = await client.query<{ n: string; ids: string[] | null }>(
    `SELECT count(*)::text AS n, (array_agg(${p.idExpr} ORDER BY ${p.idExpr}))[1:${EXAMPLE_LIMIT}] AS ids FROM ${p.from} WHERE ${p.where}`, p.params ?? [])
  return { name: p.name, strength: p.strength, pointsTo: p.pointsTo, count: Number(rows[0]!.n), examples: rows[0]!.ids ?? [] }
}

async function one(client: Client, sql: string): Promise<string> {
  return (await client.query<{ v: string }>(sql)).rows[0]!.v
}

/** Counts that frame the signals: how much billing data there is at all. Only numbers, never rows. */
async function context(client: Client): Promise<string[]> {
  const lines: string[] = []
  for (const table of ['customers', 'tenants', 'orders', 'payment_attempts', 'payment_events', 'payment_receipts', 'bank_transfer_claims'])
    lines.push(`rows ${table}: ${await one(client, `SELECT count(*)::text AS v FROM ${table}`)}`)
  const byStatus = (await client.query<{ status: string; n: string }>('SELECT status, count(*)::text AS n FROM invoices GROUP BY status ORDER BY status')).rows
  lines.push(`rows invoices: ${byStatus.reduce((sum, r) => sum + Number(r.n), 0)}${byStatus.length ? ` (${byStatus.map(r => `${r.status} ${r.n}`).join(', ')})` : ''}`)
  const range = (await client.query<{ first: string | null; last: string | null }>("SELECT to_char(min(issued_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS first, to_char(max(issued_at) AT TIME ZONE 'UTC', 'YYYY-MM-DD') AS last FROM invoices WHERE status <> 'draft'")).rows[0]!
  lines.push(`issue dates of non-draft invoices (UTC): ${range.first ? `${range.first} to ${range.last}` : 'none'}`)
  lines.push(`distinct audit actors: ${await one(client, 'SELECT count(DISTINCT actor)::text AS v FROM audit_events')}`)
  return lines
}

function render(signal: Signal): string {
  const examples = signal.examples.length ? `  examples=${signal.examples.join(',')}` : ''
  return `[${signal.strength}] points_to=${signal.pointsTo}  ${signal.name}  count=${signal.count}${examples}`
}

function parseArgs(args: string[]): { goLive: string | null } {
  let goLive: string | null = null
  for (let i = 0; i < args.length; i++) {
    if (args[i] !== '--go-live') throw new UsageError(`unknown argument "${args[i]}"`)
    const value = args[++i]
    if (value === undefined || !/^\d{4}-\d{2}-\d{2}$/.test(value) || Number.isNaN(Date.parse(`${value}T00:00:00Z`))) throw new UsageError('--go-live needs a date as YYYY-MM-DD')
    goLive = value
  }
  return { goLive }
}

class UsageError extends Error {}

/**
 * Print the test-data report. Exit code 0 when the report was produced, whatever it shows; 2 on a usage or database error.
 * Nothing is written to the database: the whole run is one READ ONLY snapshot that ends in a rollback.
 */
export async function runTestDataReport(args: string[], env: NodeJS.ProcessEnv): Promise<number> {
  let goLive: string | null
  try { ({ goLive } = parseArgs(args)) } catch (e) { process.stderr.write(`test-data-report: ${(e as Error).message}\nusage: test-data-report [--go-live YYYY-MM-DD]\n`); return 2 }
  const connectionString = env.BILLING_ARCHIVE_DATABASE_URL
  if (!connectionString) { process.stderr.write('test-data-report: BILLING_ARCHIVE_DATABASE_URL is not set\n'); return 2 }

  const client = new Client({ connectionString })
  try {
    await client.connect()
    await client.query('BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY')
    await client.query(`SET LOCAL statement_timeout = '${STATEMENT_TIMEOUT}'`)
    const database = await one(client, 'SELECT current_database() AS v')
    const signals: Signal[] = []
    for (const p of probes(goLive)) signals.push(await probe(client, p))
    const lines = await context(client)
    await client.query('ROLLBACK')

    const out = [
      'TEST-DATA REPORT FOR THE BILLING TABLES',
      'This report does not decide anything. It lists signals; a person reads them, decides, and records the decision.',
      'Counts, signal names and at most 5 example ids only. No names, emails, references or amounts are printed.',
      '',
      `database name looks like a test database: ${DATABASE_NAME_PATTERN.test(database) ? 'yes' : 'no'}`,
      ...lines,
      goLive ? `go-live date given: ${goLive}` : 'go-live date not given: the signal issued_invoices_before_go_live is not computed',
      '',
      'strength: strong = a fact about how the money moved; unknown = does not say; weak = a hint that can be wrong.',
      'points_to: real = looks like real customer money; test = looks like a fixture; unclear = cannot tell.',
      ...signals.map(render),
    ]
    process.stdout.write(`${out.join('\n')}\n`)
    return 0
  } catch (e) {
    process.stderr.write(`test-data-report: ${(e as Error).message}\n`)
    return 2
  } finally {
    await client.end().catch(() => undefined)
  }
}

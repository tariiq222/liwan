// The billing-archive commands. main.ts only starts them.
//   billing-archive export --out <absolute dir> [--label <text>]
//   billing-archive verify <dir> [--expect <data_checksum>] [--expect-manifest <sha256>] [--against [--scratch <dir>]]
//   billing-archive grants --role <name>
//   billing-archive test-data-report [--go-live YYYY-MM-DD]
// The database comes from BILLING_ARCHIVE_DATABASE_URL (a read-only role). Exit codes: 0 ok, 1 verification failed, 2 usage or error.
// D4 drop migrations must not run before the output of `verify --against` is recorded.
import path from 'node:path'
import { databaseUrl, exitCode, parseOptions, Usage } from './cli-options.js'
import { exportArchive } from './export.js'
import { hashFile, MANIFEST_FILE } from './manifest.js'
import { grantStatements } from './grants.js'
import { runTestDataReport } from './test-data-report.js'
import { verifyAgainstLive, verifyArchive } from './verify.js'

const say = (line: string) => process.stdout.write(`${line}\n`)

async function runExport(args: string[], env: NodeJS.ProcessEnv): Promise<number> {
  const { positional, values } = parseOptions(args, [], ['--out', '--label'])
  const out = values['--out']
  if (positional.length || !out) throw new Usage('export needs --out <absolute dir>')
  if (!path.isAbsolute(out)) throw new Usage('--out must be an absolute path')
  const { dir, manifest } = await exportArchive({ url: databaseUrl(env), out, label: values['--label'] ?? null })
  say(`archive: ${dir}`)
  say(`tables: ${manifest.totals.tables}, rows: ${manifest.totals.rows}, receipt files: ${manifest.totals.receipts}`)
  say(`data_checksum: ${manifest.data_checksum}`)
  say(`manifest_sha256: ${(await hashFile(path.join(dir, MANIFEST_FILE))).sha256}`)
  const nulls = Object.values(manifest.null_references)
  say(`null references: ${nulls.length} column(s), ${nulls.reduce((a, b) => a + b, 0)} value(s)`)
  const kinds = new Map<string, { columns: number; count: number }>()
  for (const anomaly of manifest.anomalies) { const kind = kinds.get(anomaly.kind) ?? { columns: 0, count: 0 }; kind.columns++; kind.count += anomaly.count; kinds.set(anomaly.kind, kind) }
  for (const [kind, { columns, count }] of kinds) say(`anomaly ${kind}: ${count} value(s) in ${columns} column(s), see manifest.json`)
  return 0
}

async function runVerify(args: string[], env: NodeJS.ProcessEnv): Promise<number> {
  const { positional, values, flags } = parseOptions(args, ['--against'], ['--expect', '--expect-manifest', '--scratch'])
  if (positional.length !== 1) throw new Usage('verify needs one archive folder')
  if (values['--scratch'] !== undefined && !flags.has('--against')) throw new Usage('--scratch only applies to --against')
  const expect = values['--expect']
  if (expect !== undefined && !/^[0-9a-f]{64}$/.test(expect)) throw new Usage('--expect needs a data_checksum (64 hex digits)')
  const expectManifest = values['--expect-manifest']
  if (expectManifest !== undefined && !/^[0-9a-f]{64}$/.test(expectManifest)) throw new Usage('--expect-manifest needs a sha256 (64 hex digits)')
  const dir = positional[0]!
  const result = await verifyArchive(dir, { expect, expectManifest })
  for (const failure of result.failures) say(`FAIL ${failure}`)
  let differences: string[] = []
  if (flags.has('--against')) {
    differences = await verifyAgainstLive(dir, databaseUrl(env), { scratch: values['--scratch'] })
    for (const difference of differences) say(`DIFF ${difference}`)
  }
  const ok = result.ok && differences.length === 0
  if (result.manifest) say(`${ok ? 'OK' : 'FAILED'}: data_checksum ${result.manifest.data_checksum}${flags.has('--against') ? ' (compared with the live database)' : ''}`)
  else say('FAILED')
  return ok ? 0 : 1
}

function runGrants(args: string[]): Promise<number> {
  const { positional, values } = parseOptions(args, [], ['--role'])
  if (positional.length || !values['--role']) throw new Usage('grants needs --role <name>')
  for (const statement of grantStatements(values['--role'])) say(statement)
  return Promise.resolve(0)
}

/** Runs one command line and returns the exit code. Every failure is reported here, once. */
export function runCli(argv: string[], env: NodeJS.ProcessEnv): Promise<number> {
  const [command, ...rest] = argv
  return exitCode(async () => {
    switch (command) {
      case 'export': return runExport(rest, env)
      case 'verify': return runVerify(rest, env)
      case 'grants': return runGrants(rest)
      case 'test-data-report': return runTestDataReport(rest, env)
      default: throw new Usage(command ? `unknown command ${command}` : 'a command is required')
    }
  })
}

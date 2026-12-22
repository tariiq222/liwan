// billing-archive: export the billing records of the control plane to a self-checking folder, and verify one.
//   billing-archive export --out <dir> [--label <text>]
//   billing-archive verify <dir> [--against]
//   billing-archive test-data-report [--go-live YYYY-MM-DD]
// The database comes from BILLING_ARCHIVE_DATABASE_URL (a read-only role). Exit codes: 0 ok, 1 verification failed, 2 usage or error.
// D4 drop migrations must not run before the output of `verify --against` is recorded.
import { ArchiveAbort } from './canonical.js'
import { exportArchive } from './export.js'
import { runTestDataReport } from './test-data-report.js'
import { verifyAgainstLive, verifyArchive } from './verify.js'

const URL_VARIABLE = 'BILLING_ARCHIVE_DATABASE_URL'
const USAGE = `usage: billing-archive export --out <dir> [--label <text>]
       billing-archive verify <dir> [--against]
       billing-archive test-data-report [--go-live YYYY-MM-DD]
The database is read from ${URL_VARIABLE}.`

class Usage extends Error {}

function options(args: string[], flags: string[], valued: string[]): { positional: string[]; values: Record<string, string>; flags: Set<string> } {
  const positional: string[] = [], values: Record<string, string> = {}, seen = new Set<string>()
  for (let i = 0; i < args.length; i++) {
    const arg = args[i]!
    if (valued.includes(arg)) { const value = args[++i]; if (value === undefined) throw new Usage(`${arg} needs a value`); values[arg] = value }
    else if (flags.includes(arg)) seen.add(arg)
    else if (arg.startsWith('--')) throw new Usage(`unknown option ${arg}`)
    else positional.push(arg)
  }
  return { positional, values, flags: seen }
}

function databaseUrl(): string {
  const url = process.env[URL_VARIABLE]
  if (!url) throw new Usage(`${URL_VARIABLE} is required`)
  return url
}

async function runExport(args: string[]): Promise<number> {
  const { positional, values } = options(args, [], ['--out', '--label'])
  if (positional.length || !values['--out']) throw new Usage('export needs --out <dir>')
  const { dir, manifest } = await exportArchive({ url: databaseUrl(), out: values['--out'], label: values['--label'] ?? null })
  console.log(`archive: ${dir}`)
  console.log(`tables: ${manifest.totals.tables}, rows: ${manifest.totals.rows}, receipt files: ${manifest.totals.receipts}`)
  console.log(`data_checksum: ${manifest.data_checksum}`)
  for (const anomaly of manifest.anomalies) console.log(`anomaly ${anomaly.kind}: ${anomaly.table}.${anomaly.column} x${anomaly.count}${anomaly.sample_ids ? ` (${anomaly.sample_ids.slice(0, 5).join(', ')})` : ''}`)
  return 0
}

async function runVerify(args: string[]): Promise<number> {
  const { positional, flags } = options(args, ['--against'], [])
  if (positional.length !== 1) throw new Usage('verify needs one archive folder')
  const result = await verifyArchive(positional[0]!)
  for (const failure of result.failures) console.log(`FAIL ${failure}`)
  let differences: string[] = []
  if (flags.has('--against')) {
    differences = await verifyAgainstLive(positional[0]!, databaseUrl())
    for (const difference of differences) console.log(`DIFF ${difference}`)
  }
  const ok = result.ok && differences.length === 0
  if (result.manifest) console.log(`${ok ? 'OK' : 'FAILED'}: data_checksum ${result.manifest.data_checksum}${flags.has('--against') ? ' (compared with the live database)' : ''}`)
  else console.log('FAILED')
  return ok ? 0 : 1
}

async function main(argv: string[]): Promise<number> {
  const [command, ...rest] = argv
  switch (command) {
    case 'export': return runExport(rest)
    case 'verify': return runVerify(rest)
    case 'test-data-report': return runTestDataReport(rest, process.env)
    default: throw new Usage(command ? `unknown command ${command}` : 'a command is required')
  }
}

main(process.argv.slice(2)).then(code => { process.exitCode = code }, error => {
  if (error instanceof Usage) console.error(`billing-archive: ${error.message}\n${USAGE}`)
  else console.error(`billing-archive: ${error instanceof ArchiveAbort ? 'refused: ' : ''}${error instanceof Error ? error.message : String(error)}`)
  process.exitCode = 2
})

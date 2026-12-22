// What every billing-archive command shares: the usage text, the option parser, the name of the database variable and the one place
// that turns a failure into a message and an exit code (0 ok, 1 verification failed, 2 usage or refusal).
import { ArchiveAbort } from './canonical.js'

export const URL_VARIABLE = 'BILLING_ARCHIVE_DATABASE_URL'
export const USAGE = `usage: billing-archive export --out <absolute dir> [--label <text>]
       billing-archive verify <dir> [--expect <data_checksum>] [--expect-manifest <sha256>] [--against [--scratch <dir>]]
       billing-archive grants --role <name>
       billing-archive test-data-report [--go-live YYYY-MM-DD]
The database is read from ${URL_VARIABLE}.`

/** A wrong command line: the message and the usage go to stderr and the exit code is 2. */
export class Usage extends Error {}

export type Parsed = { positional: string[]; values: Record<string, string>; flags: Set<string> }

export function parseOptions(args: string[], flags: string[], valued: string[]): Parsed {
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

export function databaseUrl(env: NodeJS.ProcessEnv): string {
  const url = env[URL_VARIABLE]
  if (!url) throw new Usage(`${URL_VARIABLE} is required`)
  return url
}

/** Runs a command and returns its exit code; a usage error, a refusal or any other failure is printed once and gives 2. */
export async function exitCode(work: () => Promise<number>): Promise<number> {
  try { return await work() } catch (error) {
    if (error instanceof Usage) process.stderr.write(`billing-archive: ${error.message}\n${USAGE}\n`)
    else process.stderr.write(`billing-archive: ${error instanceof ArchiveAbort ? 'refused: ' : ''}${error instanceof Error ? error.message : String(error)}\n`)
    return 2
  }
}

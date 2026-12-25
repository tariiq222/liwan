import type { Pool } from 'pg'
import type { Config } from '../config.js'

/** Trim first, then 3-1000 characters, counted as the database's own checks count them: a character outside the basic plane (an emoji) is one, not two. */
export function reason(text: string | undefined): string {
  const trimmed = text?.trim()
  const characters = [...trimmed ?? ''].length
  if (!trimmed || characters < 3 || characters > 1000) throw new Error('reason of 3-1000 characters required')
  return trimmed
}

export function uuid(text: string | undefined): string {
  if (!text || !/^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/.test(text)) throw new Error('UUID required')
  return text
}

/** Names the writers the platform itself uses; a person may not take them. */
const RESERVED_OPERATOR_NAMES = ['operator', 'system']

/** The audit actor of a break-glass command: `cli:<name>`, from the required `--operator` name. Never anonymous and never a default. */
export function operatorName(flag: string | undefined): string {
  if (flag === undefined) throw new Error('--operator <name> required')
  if (!/^[A-Za-z0-9._@-]{1,64}$/.test(flag)) throw new Error('operator name of 1-64 characters (letters, digits, . _ @ -) required')
  if (RESERVED_OPERATOR_NAMES.includes(flag.toLowerCase())) throw new Error(`operator name ${flag} is reserved`)
  return `cli:${flag}`
}

export type ParsedArgs = { positional: string[]; reason: string; operator: string; dryRun: boolean; options: Record<string, string>; switches: ReadonlySet<string> }

/**
 * Splits a command's arguments into its positionals and flags. `--reason`, `--operator` and `--dry-run` are always accepted;
 * `spec.options` names the command's own `--name value` flags and `spec.switches` its flags without a value. An unknown or repeated flag, a flag without a value, and a
 * missing or extra positional are refused, so nothing runs on a mistyped command.
 */
export function parseArgs(args: string[], spec: { positional: readonly string[]; options?: readonly string[]; switches?: readonly string[] }): ParsedArgs {
  const valued = new Set(['reason', 'operator', ...(spec.options ?? [])])
  const positional: string[] = []
  const flags: Record<string, string> = {}
  const valueless = new Set(['dry-run', ...(spec.switches ?? [])])
  const switches = new Set<string>()
  for (let at = 0; at < args.length; at++) {
    const token = args[at]!
    if (!token.startsWith('--')) { positional.push(token); continue }
    const name = token.slice(2)
    if (valueless.has(name)) {
      if (switches.has(name)) throw new Error(`${token} given twice`)
      switches.add(name)
      continue
    }
    if (!valued.has(name)) throw new Error(`unknown flag ${token}`)
    if (Object.hasOwn(flags, name)) throw new Error(`${token} given twice`)
    const value = args[++at]
    if (value === undefined || value.startsWith('--')) throw new Error(`${token} requires a value`)
    flags[name] = value
  }
  if (positional.length !== spec.positional.length) throw new Error(`expected ${spec.positional.length} argument(s): ${spec.positional.join(' ') || '(none)'}`)
  const { reason: reasonFlag, operator: operatorFlag, ...options } = flags
  const dryRun = switches.delete('dry-run')
  return { positional, reason: reason(reasonFlag), operator: operatorName(operatorFlag), dryRun, options, switches }
}

export type CliContext = {
  pool: Pool; config: Config; out: (line: string) => void
  /** How a command that has to wait does it; replaced only by tests. */
  wait?: (seconds: number) => Promise<void>
}
export type CliCommand = (context: CliContext, args: string[]) => Promise<void>

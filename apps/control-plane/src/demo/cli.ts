import { parseArgs, type CliCommand } from '../admin-cli/args.js'
import { recordCliAudit, runAudited } from '../admin-cli/audit.js'
import { transaction } from '../db.js'
import { endSession, lockAllocation } from './transitions.js'

// The operator's commands for the disposable demos. They write the database only: the shared worker applies an extension and drops
// what was ended here. An audit row holds the slug, the hours and the reason, so a reason must never name a visitor.

const SLUG = /^demo-[a-f0-9]{12}$/
const MAX_EXTENSION_HOURS = 24
const CLEAR_COOLDOWN = '--clear-cooldown'

function slugOf(text: string | undefined): string {
  if (!text || !SLUG.test(text)) throw new Error('demo slug (demo- and 12 hex characters) required')
  return text
}

function hoursOf(text: string | undefined): number {
  const hours = Number(text)
  if (!text || !/^\d+$/.test(text) || hours < 1 || hours > MAX_EXTENSION_HOURS) throw new Error(`--hours 1..${MAX_EXTENSION_HOURS} required`)
  return hours
}

/** `demo-list`: every demo whose database may still exist. No visitor data. */
const demoList: CliCommand = async ({ pool, out }, args) => {
  if (args.length) throw new Error('demo-list takes no arguments')
  const { rows } = await pool.query<{ slug: string; request_id: string; state: string; expires_at: Date }>(
    'SELECT slug, request_id, state, expires_at FROM demo_sessions WHERE dropped_at IS NULL ORDER BY created_at, slug')
  for (const row of rows) out([row.slug, row.request_id, row.state, row.expires_at.toISOString()].join('\t'))
}

/** `demo-extend <slug> --hours <1..24>`: moves the expiry of an active demo. */
const demoExtend: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: ['slug'], options: ['hours'] })
  const slug = slugOf(parsed.positional[0])
  const hours = hoursOf(parsed.options.hours)
  const until = await runAudited(pool, parsed, { action: 'demo.extended', subject: slug, metadata: { hours } }, handle => transaction(handle, async client => {
    const extended = await client.query<{ expires_at: Date }>(
      `UPDATE demo_sessions SET expires_at = expires_at + make_interval(hours => $2), extended_count = extended_count + 1
       WHERE slug=$1 AND state='active' AND expires_at > now() RETURNING expires_at`, [slug, hours])
    return extended.rows[0]?.expires_at ?? null
  }), result => result !== null)
  if (!until) throw new Error('demo is not active')
  out(parsed.dryRun ? `dry run: would extend ${slug} to ${until.toISOString()}` : `extended ${slug} to ${until.toISOString()}; the shared worker applies it`)
}

/** `--clear-cooldown` is a flag without a value, which `parseArgs` does not know: it is taken out before the rest is parsed. */
function takeClearCooldown(args: string[]): { clearCooldown: boolean; rest: string[] } {
  const rest = args.filter(arg => arg !== CLEAR_COOLDOWN)
  if (args.length - rest.length > 1) throw new Error(`${CLEAR_COOLDOWN} given twice`)
  return { clearCooldown: rest.length !== args.length, rest }
}

/** `demo-drop <slug> [--clear-cooldown]`: ends a demo now; with the flag the address may start another one, also after the demo ended. */
const demoDrop: CliCommand = async ({ pool, out }, args) => {
  const { clearCooldown, rest } = takeClearCooldown(args)
  const parsed = parseArgs(rest, { positional: ['slug'] })
  const slug = slugOf(parsed.positional[0])
  const outcome = await runAudited(pool, parsed, { action: 'demo.dropped', subject: slug }, handle => transaction(handle, async client => {
    const session = (await client.query<{ id: string }>('SELECT id FROM demo_sessions WHERE slug=$1 FOR UPDATE', [slug])).rows[0]
    if (!session) return 'not_found'
    if (await endSession(client, session.id, { reason: 'operator', revokeClaim: clearCooldown })) return 'dropped'
    if (!clearCooldown) return 'already_ended'
    const cleared = await client.query('UPDATE demo_claims SET revoked_at=now() WHERE session_id=$1 AND revoked_at IS NULL', [session.id])
    return cleared.rowCount ? 'cooldown_cleared' : 'already_ended'
  }), result => result === 'dropped' || result === 'cooldown_cleared')
  if (outcome === 'not_found') throw new Error('demo not found')
  const prefix = parsed.dryRun && outcome !== 'already_ended' ? 'dry run: would be ' : ''
  out(`${prefix}${outcome === 'dropped' ? 'dropped' : outcome === 'cooldown_cleared' ? 'cooldown cleared' : 'already ended'}: ${slug}`)
}

/** `demo-drain`: ends every live demo, for a release; their addresses may start again. Prints how many. */
const demoDrain: CliCommand = async ({ pool, out }, args) => {
  const parsed = parseArgs(args, { positional: [] })
  const count = await transaction(pool, async client => {
    // First in the engine's lock order: a demo that is being made at this moment is committed, and so seen, before the list is read.
    await lockAllocation(client)
    const live = (await client.query<{ id: string; slug: string }>("SELECT id, slug FROM demo_sessions WHERE state IN ('provisioning', 'active') ORDER BY slug FOR UPDATE")).rows
    if (parsed.dryRun) return live.length
    for (const session of live) {
      await endSession(client, session.id, { reason: 'drained', revokeClaim: true })
      await recordCliAudit(client, parsed, { action: 'demo.dropped', subject: session.slug })
    }
    return live.length
  })
  out(parsed.dryRun ? `dry run: would drop ${count}` : String(count))
}

export const demoCommands: Record<string, CliCommand> = { 'demo-list': demoList, 'demo-extend': demoExtend, 'demo-drop': demoDrop, 'demo-drain': demoDrain }

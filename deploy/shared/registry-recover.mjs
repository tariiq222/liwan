#!/usr/bin/env node
/**
 * Offline recovery for a stuck tenant-registry publication barrier (#447).
 *
 * The control plane creates `<registry>.pending` before it commits authority changes and removes it after
 * the new snapshot is durable. The barrier records `{"snapshotRevision":N}`, the revision that publication
 * will make durable. If the publisher crashes, the barrier stays and every reader fails closed: the guard
 * refuses to start and any running guard answers 503 `tenant_registry_unavailable`.
 *
 * A crash after the SQL commit but before the registry file is replaced leaves the OLD file next to a
 * barrier. Clearing the barrier then would serve a tenant that was just disabled. The file is only proven
 * current when its `snapshotRevision` is at least N, because the file is replaced strictly after the commit.
 * Below N the committed authority is unknown to this tool (the commit may or may not have happened), so it
 * refuses and the operator republishes from the authority through the control plane
 * (`POST /v1/registry/recover`, `recoverRegistry` in apps/control-plane/src/shared/registry-store.ts).
 *
 * This tool needs no control plane, no database and no network. It:
 *   - requires `--registry <absolute path>`;
 *   - refuses unless the published registry file parses and validates;
 *   - refuses unless `<path>.pending` exists, is a regular file and records the revision it was publishing;
 *   - refuses unless the registry's `snapshotRevision` is at least the barrier's;
 *   - without `--confirm` only prints the plan (dry run);
 *   - with `--confirm` removes ONLY `<path>.pending` and `<path>.publisher-lock`.
 * It never writes, truncates or renames the registry JSON.
 *
 * A publisher that dies hard (SIGKILL, OOM, host loss) also leaves `<path>.publisher-lock`, and
 * `withPublicationLock` never reclaims it by TTL or pid, so the control plane's own recovery route
 * (`recoverRegistry`) fails with `registry_lock_unavailable` until the lock is gone. When this tool refuses
 * to clear the barrier, `--release-lock` removes ONLY `<path>.publisher-lock`. It never touches `.pending` or
 * the registry JSON, so readers stay closed until the control plane republishes from the database.
 *
 * The operator MUST stop every publisher first: a paused publisher can still resume, and recovery must not
 * race a live writer. `apps/control-plane/src/shared/registry-publisher.ts` states the same rule.
 */
import { lstatSync, readFileSync, unlinkSync } from 'node:fs'
import { isAbsolute } from 'node:path'
import { pathToFileURL } from 'node:url'
import { validateRegistry } from '../../apps/web/server/utils/tenantRegistry.ts'

const REFUSED = 1
const USAGE = 2

export class RecoveryRefused extends Error {
  constructor(code, detail = '') { super(code); this.code = code; this.detail = detail }
}

/** Reads and validates the published registry; the barrier does not block this check. */
export function verifyRegistry(path) {
  if (!isAbsolute(path)) throw new RecoveryRefused('registry_path_not_absolute', path)
  let bytes
  try { bytes = readFileSync(path, 'utf8') }
  catch (error) {
    if (error.code === 'ENOENT') throw new RecoveryRefused('registry_missing', path)
    throw new RecoveryRefused('registry_unreadable', path)
  }
  let parsed
  try { parsed = JSON.parse(bytes) }
  catch { throw new RecoveryRefused('registry_invalid', 'the registry is not valid JSON') }
  try { return validateRegistry(parsed) }
  catch { throw new RecoveryRefused('registry_invalid', 'the registry does not satisfy the published schema') }
}

/** Returns the snapshot revision the interrupted publication was going to make durable. */
function barrierRevision(path) {
  let stat
  try { stat = lstatSync(path) }
  catch (error) {
    if (error.code === 'ENOENT') throw new RecoveryRefused('barrier_missing', `${path} does not exist`)
    throw new RecoveryRefused('barrier_unreadable', path)
  }
  // completePublication only accepts a regular marker; a symlink (or a directory) is not a publication barrier.
  if (!stat.isFile() || stat.isSymbolicLink()) throw new RecoveryRefused('barrier_invalid', `${path} is not a regular file`)
  let recorded
  try { recorded = JSON.parse(readFileSync(path, 'utf8')) }
  catch { throw new RecoveryRefused('barrier_unverifiable', `${path} does not record a snapshot revision`) }
  if (recorded?.sourceConfirmationRequired === true) throw new RecoveryRefused('source_confirmation_required', 'recover through the control plane to revalidate the current founding execution; offline flags cannot confirm delivery')
  const keys = recorded && typeof recorded === 'object' ? Object.keys(recorded) : []
  if (keys.length !== 1 || keys[0] !== 'snapshotRevision' || !Number.isSafeInteger(recorded.snapshotRevision) || recorded.snapshotRevision < 1) {
    throw new RecoveryRefused('barrier_unverifiable', `${path} does not record a snapshot revision`)
  }
  return recorded.snapshotRevision
}

/** The pid recorded by withPublicationLock, shown to the operator as evidence; never used to decide. */
function recordedPid(path) {
  try {
    const { pid } = JSON.parse(readFileSync(path, 'utf8'))
    return Number.isSafeInteger(pid) ? pid : null
  } catch { return null }
}

function lockEvidence(path) {
  try {
    const stat = lstatSync(path)
    return stat.isFile() && !stat.isSymbolicLink()
  } catch (error) {
    if (error.code === 'ENOENT') return false
    throw new RecoveryRefused('publisher_lock_unreadable', path)
  }
}

/**
 * Plans, and with `confirm` performs, the removal of the two marker files. Returns an audit record;
 * throws RecoveryRefused (or the filesystem error) without touching anything when the precondition fails.
 */
export function recoverRegistry({ registry, confirm = false }) {
  if (typeof registry !== 'string' || !registry) throw new RecoveryRefused('registry_path_required')
  // Only a literal `true` may authorize the destructive path; any other value is a dry run.
  if (confirm !== true && confirm !== false) throw new RecoveryRefused('invalid_confirm')
  const snapshot = verifyRegistry(registry)
  const barrier = `${registry}.pending`
  const barrierSnapshotRevision = barrierRevision(barrier)
  // The file is replaced only after the commit, so a file at or past the barrier's revision carries it.
  if (snapshot.snapshotRevision < barrierSnapshotRevision) {
    throw new RecoveryRefused('registry_behind_barrier', `the registry is at revision ${snapshot.snapshotRevision} but the interrupted publication targets revision ${barrierSnapshotRevision}`)
  }
  const lock = `${registry}.publisher-lock`
  const hasLock = lockEvidence(lock)
  const plan = { registry, barrier, publisherLock: hasLock ? lock : null, snapshotRevision: snapshot.snapshotRevision, barrierSnapshotRevision, targets: snapshot.targets.length, confirm }
  if (!confirm) return { ...plan, recovered: false, removed: [] }
  // Remove the barrier last: while it exists readers stay closed, even if this process dies mid-recovery.
  if (hasLock) unlinkSync(lock)
  unlinkSync(barrier)
  return { ...plan, recovered: true, removed: [hasLock && lock, barrier].filter(Boolean) }
}

/**
 * Plans, and with `confirm` performs, the removal of a left-behind `<registry>.publisher-lock` ONLY.
 * Valid only after every publisher is stopped (the same rule as recovery; staleness cannot be proven from a
 * pid across containers). `.pending` and the registry JSON are never touched, so readers stay closed.
 */
export function releasePublisherLock({ registry, confirm = false }) {
  if (typeof registry !== 'string' || !registry) throw new RecoveryRefused('registry_path_required')
  if (!isAbsolute(registry)) throw new RecoveryRefused('registry_path_not_absolute', registry)
  if (confirm !== true && confirm !== false) throw new RecoveryRefused('invalid_confirm')
  const lock = `${registry}.publisher-lock`
  if (!lockEvidence(lock)) throw new RecoveryRefused('lock_missing', `${lock} does not exist or is not a regular file`)
  const barrier = `${registry}.pending`
  let barrierPresent = true
  try { lstatSync(barrier) }
  catch (error) {
    if (error.code !== 'ENOENT') throw new RecoveryRefused('barrier_unreadable', barrier)
    barrierPresent = false
  }
  const plan = { registry, publisherLock: lock, recordedPid: recordedPid(lock), barrier, barrierPresent, confirm }
  if (!confirm) return { ...plan, released: false }
  unlinkSync(lock)
  return { ...plan, released: true }
}

function parseArguments(argv) {
  const options = { registry: undefined, confirm: false, releaseLock: false, help: false }
  for (let index = 0; index < argv.length; index++) {
    const argument = argv[index]
    if (argument === '--confirm') options.confirm = true
    else if (argument === '--dry-run') options.confirm = false
    else if (argument === '--release-lock') options.releaseLock = true
    else if (argument === '--help' || argument === '-h') options.help = true
    else if (argument === '--registry') {
      const value = argv[++index]
      if (value === undefined || value.startsWith('--')) throw new RecoveryRefused('registry_path_required')
      options.registry = value
    } else if (argument.startsWith('--registry=')) options.registry = argument.slice('--registry='.length)
    else throw new RecoveryRefused('unknown_argument', argument)
  }
  return options
}

const usage = 'usage: node deploy/shared/registry-recover.mjs --registry <absolute path> [--release-lock] [--confirm]'
const lockHint = 'If a crashed publisher left a .publisher-lock, the control plane cannot recover until it is released: with every publisher stopped, run this tool with --release-lock --confirm (it removes only the lock).'
const refusalText = code => ({
  registry_path_required: 'a registry path is required',
  registry_path_not_absolute: 'the registry path must be absolute',
  registry_missing: 'the registry file does not exist',
  registry_unreadable: 'the registry file cannot be read',
  registry_invalid: 'the registry file is invalid; fix or republish it before removing the barrier',
  registry_behind_barrier: `the registry file is older than the interrupted publication, so it may predate a committed change (for example a disabled tenant); the barrier was kept. Recover through the control plane (POST /v1/registry/recover) so the file is republished from the database. ${lockHint}`,
  source_confirmation_required: 'this publication requires current source confirmation; recover through the control plane and retain the publication barrier',
  barrier_unverifiable: `the publication barrier does not record which snapshot it was publishing, so the registry cannot be proven current; the barrier was kept. Recover through the control plane (POST /v1/registry/recover). ${lockHint}`,
  lock_missing: 'there is no publisher lock to release; nothing was changed',
  barrier_missing: 'there is no publication barrier to recover; nothing was changed',
  barrier_invalid: 'the publication barrier is not a regular file; inspect it manually',
  publisher_lock_unreadable: 'the publisher lock cannot be inspected; stop every publisher first',
  invalid_confirm: 'the confirm flag must be a boolean',
}[code] ?? 'refused')

function main(argv) {
  let options
  try { options = parseArguments(argv) }
  catch (error) {
    console.error(`registry-recover: ${refusalText(error.code)} (${error.code})`)
    console.error(usage)
    return USAGE
  }
  if (options.help) { console.log(usage); return 0 }
  if (!options.registry) {
    console.error('registry-recover: a registry path is required (registry_path_required)')
    console.error(usage)
    return USAGE
  }
  if (options.releaseLock) return releaseLock(options)
  let result
  try { result = recoverRegistry(options) }
  catch (error) {
    if (!(error instanceof RecoveryRefused)) throw error
    console.error(`registry-recover: ${refusalText(error.code)} (${error.code})`)
    if (error.detail) console.error(`  ${error.detail}`)
    return REFUSED
  }
  // One line per fact so an operator log is greppable and the plan is auditable before and after.
  console.log(`registry: ${result.registry}`)
  console.log(`snapshot: revision ${result.snapshotRevision}, ${result.targets} target(s), valid`)
  console.log(`barrier: ${result.barrier} (publishing revision ${result.barrierSnapshotRevision}, present in the registry)`)
  console.log(`publisher lock: ${result.publisherLock ?? 'absent'}`)
  console.log('the registry JSON is not modified')
  if (!result.recovered) {
    console.log('dry run: stop every registry publisher, then re-run with --confirm to remove these files')
    return 0
  }
  for (const path of result.removed) console.log(`removed: ${path}`)
  console.log('recovered: the registry is published again; restart the guard')
  return 0
}

function releaseLock(options) {
  let result
  try { result = releasePublisherLock(options) }
  catch (error) {
    if (!(error instanceof RecoveryRefused)) throw error
    console.error(`registry-recover: ${refusalText(error.code)} (${error.code})`)
    if (error.detail) console.error(`  ${error.detail}`)
    return REFUSED
  }
  console.log(`registry: ${result.registry}`)
  console.log(`publisher lock: ${result.publisherLock} (recorded pid ${result.recordedPid ?? 'unreadable'}; confirm that publisher is stopped)`)
  console.log(`barrier: ${result.barrierPresent ? `${result.barrier} (kept)` : 'absent'}`)
  console.log('the publication barrier and the registry JSON are not modified')
  if (!result.released) {
    console.log('dry run: stop every registry publisher, then re-run with --release-lock --confirm to remove the lock')
    return 0
  }
  console.log(`removed: ${result.publisherLock}`)
  console.log(result.barrierPresent
    ? 'released the lock only: readers stay closed (503) until the control plane republishes; start it and call POST /v1/registry/recover'
    : 'released the lock only: there is no publication barrier, so readers are unaffected')
  return 0
}

if (import.meta.url === pathToFileURL(process.argv[1] ?? '').href) process.exit(main(process.argv.slice(2)))

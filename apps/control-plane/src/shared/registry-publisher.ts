import { open, rename, unlink, lstat, chmod, stat } from 'node:fs/promises'
import { dirname, isAbsolute } from 'node:path'
import { randomUUID } from 'node:crypto'

/** The snapshot holds only hosts, tenant ids, database names and revisions, no secret. The guard, web, tiktok-relay and ai
 * read it as other users than the publisher, so it is world-readable; the explicit chmod keeps a restrictive umask from narrowing it. */
export const REGISTRY_FILE_MODE = 0o644
/** The directory holding a registry file must be traversable by those same readers. The publisher owns this mode and sets it
 * before every publication, so it holds whatever created the directory (a host script, a container mount, a restrictive umask). */
export const REGISTRY_DIR_MODE = 0o755

async function ensureReadableDirectory(path: string): Promise<void> {
  const directory = dirname(path)
  if (((await stat(directory)).mode & 0o777) === REGISTRY_DIR_MODE) return
  // Only the directory's owner may change its mode; otherwise the operator must fix the mount or the worker account.
  await chmod(directory, REGISTRY_DIR_MODE).catch((error: unknown) => {
    const code = (error as NodeJS.ErrnoException)?.code
    if (code === 'EPERM' || code === 'EACCES') throw new Error('registry_dir_mode_unavailable: the registry directory must be mode 0755 or owned by the worker account', { cause: error })
    throw error
  })
}
async function syncDirectory(path: string): Promise<void> {
  const directory = await open(dirname(path), 'r')
  try { await directory.sync() } finally { await directory.close() }
}
export async function withPublicationLock<T>(path: string, action: () => Promise<T>): Promise<T> {
  if (!isAbsolute(path)) throw new Error('registry_path_invalid')
  await ensureReadableDirectory(path)
  return withPublicationLockInExistingDirectory(path, action)
}

/** Single shared local filesystem only. Never reclaim by TTL/PID: a paused
 * publisher may still resume. Crash leftovers require offline operator repair
 * after stopping all publishers, preserving any pending barrier. */
export async function withPublicationLockInExistingDirectory<T>(path: string, action: () => Promise<T>): Promise<T> {
  if (!isAbsolute(path)) throw new Error('registry_path_invalid')
  const lockPath = `${path}.publisher-lock`
  const lock = await open(lockPath, 'wx', 0o600).catch((error: unknown) => {
    if ((error as NodeJS.ErrnoException)?.code === 'EEXIST') throw new Error('registry_lock_unavailable', { cause: error })
    throw error
  })
  try {
    await lock.writeFile(JSON.stringify({ owner: randomUUID(), pid: process.pid }))
    await lock.sync()
    await syncDirectory(path)
    return await action()
  } finally {
    await lock.close()
    await unlink(lockPath)
    await syncDirectory(path)
  }
}
/** Low-level primitive: caller must hold withPublicationLock for this same path
 * across SQL mutation and completion. Exported for focused fault tests only.
 * The barrier records `{"snapshotRevision":N}`, the revision the publication will make durable.
 * `deploy/shared/registry-recover.mjs` reads it: a registry file below N may predate a committed
 * change, so that tool must refuse to clear the barrier. */
export async function beginPublication(path: string, snapshotRevision: number, sourceConfirmationRequired = false): Promise<void> {
  if (!isAbsolute(path)) throw new Error('registry_path_invalid')
  if (!Number.isSafeInteger(snapshotRevision) || snapshotRevision < 1) throw new Error('registry_revision_invalid')
  const marker = await open(`${path}.pending`, 'wx', 0o600)
  try { await marker.writeFile(JSON.stringify({ snapshotRevision, ...(sourceConfirmationRequired ? { sourceConfirmationRequired: true } : {}) })); await marker.sync() }
  finally { await marker.close() }
  await syncDirectory(path)
}
/** Caller holds both withPublicationLock and registry session lock; authority already committed. Errors
 * deliberately leave the pending marker and any temp evidence, never restore old data. */
export async function completePublication(path: string, snapshot: unknown, beforeVisible?: () => Promise<void>): Promise<void> {
  const marker = await lstat(`${path}.pending`)
  if (!marker.isFile() || marker.isSymbolicLink()) throw new Error('registry_marker_invalid')
  const bytes = JSON.stringify(snapshot)
  const temporary = `${path}.${randomUUID()}.tmp`
  const file = await open(temporary, 'wx', REGISTRY_FILE_MODE)
  try { await file.chmod(REGISTRY_FILE_MODE); await file.writeFile(bytes); await file.sync() } finally { await file.close() }
  await beforeVisible?.()
  await rename(temporary, path)
  await syncDirectory(path)
  await beforeVisible?.()
  await unlink(`${path}.pending`)
  await syncDirectory(path)
}

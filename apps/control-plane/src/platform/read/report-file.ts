import { constants } from 'node:fs'
import { lstat, open, readdir } from 'node:fs/promises'
import { isAbsolute, join } from 'node:path'
import { HOST_ID_PATTERN, hostReleaseFileSchema, type HostReleaseFile } from '@liwan/commercial-contracts/platform/read'

// Same hardening as `readReport` in `shared/backup-status.ts`; the two readers should merge once PR 1210 has reshaped that file.
export const HOST_REPORT_MAX_FILES = 32
export const HOST_REPORT_MAX_BYTES = 16 * 1024
// The id is checked against the contract's pattern below, which also refuses the ids of the backup evidence files that share the directory.
const FILE_NAME = /^host-release\.([a-z0-9][a-z0-9-]{0,62})\.json$/

export const hostReportFileName = (hostId: string) => `host-release.${hostId}.json`

/** The report directory when it is an absolute path to a real directory that group and others cannot write; else undefined. */
export async function hostReportDirectory(path: string | undefined): Promise<string | undefined> {
  if (!path || !isAbsolute(path)) return undefined
  try {
    const stat = await lstat(path)
    return stat.isDirectory() && !(stat.mode & 0o022) ? path : undefined
  } catch {
    return undefined
  }
}

/** The host ids that have a report file, sorted, at most `HOST_REPORT_MAX_FILES`; `truncated` says that more files exist than were taken. */
export async function listHostReportIds(directory: string): Promise<{ ids: string[]; truncated: boolean }> {
  const names = await readdir(directory)
  const ids = names.flatMap(name => FILE_NAME.exec(name)?.[1] ?? []).filter(id => HOST_ID_PATTERN.test(id)).sort()
  return { ids: ids.slice(0, HOST_REPORT_MAX_FILES), truncated: ids.length > HOST_REPORT_MAX_FILES }
}

/**
 * One host's report, or null when the file is missing, oversize, not a plain private file, not valid JSON, not the contract,
 * or names another host. O_NOFOLLOW rejects links and O_NONBLOCK keeps a FIFO from holding the request open.
 */
export async function readHostReport(directory: string, hostId: string): Promise<HostReleaseFile | null> {
  if (!HOST_ID_PATTERN.test(hostId)) return null
  try {
    const file = await open(join(directory, hostReportFileName(hostId)), constants.O_RDONLY | constants.O_NOFOLLOW | constants.O_NONBLOCK)
    try {
      const stat = await file.stat()
      if (!stat.isFile() || stat.nlink !== 1 || (stat.mode & 0o022) !== 0 || stat.size > HOST_REPORT_MAX_BYTES) return null
      const buffer = Buffer.alloc(HOST_REPORT_MAX_BYTES + 1)
      const { bytesRead } = await file.read(buffer)
      if (bytesRead !== stat.size) return null
      const parsed = hostReleaseFileSchema.safeParse(JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(buffer.subarray(0, bytesRead))))
      return parsed.success && parsed.data.host_id === hostId ? parsed.data : null
    } finally {
      await file.close()
    }
  } catch {
    return null
  }
}

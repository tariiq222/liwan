import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { execFileSync } from 'node:child_process'
import { chmod, link, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { hostReleaseFileSchema } from '@liwan/commercial-contracts/platform/read'
import { HOST_REPORT_MAX_BYTES, HOST_REPORT_MAX_FILES, hostReportDirectory, hostReportFileName, listHostReportIds, readHostReport } from '../report-file.js'

const at = '2026-12-22T10:00:00Z'
const commit = 'a'.repeat(40)
const file = (hostId: string) => ({
  contract: 1, host_id: hostId, observed_at: at, order: ['default'],
  pools: { default: { served: { commit, ref: 'refs/tags/release/19.0.1.0.6', at }, run: null, halted: null, grace: null } },
})

describe('host release report files', () => {
  let directory: string
  beforeEach(async () => {
    directory = await mkdtemp(join(tmpdir(), 'host-reports-'))
    await chmod(directory, 0o755)
  })
  afterEach(async () => { await rm(directory, { recursive: true, force: true }) })

  const put = async (hostId: string, content: string, mode = 0o644) => {
    const path = join(directory, hostReportFileName(hostId))
    await writeFile(path, content, { mode })
    await chmod(path, mode)
    return path
  }

  describe('hostReportDirectory', () => {
    it('accepts an absolute directory that group and others cannot write', async () => {
      expect(await hostReportDirectory(directory)).toBe(directory)
    })
    it('refuses nothing configured, a relative path, a missing path, a file and a group- or world-writable directory', async () => {
      const plain = await put('host-1', '{}')
      expect(await hostReportDirectory(undefined)).toBeUndefined()
      expect(await hostReportDirectory('relative/dir')).toBeUndefined()
      expect(await hostReportDirectory(join(directory, 'absent'))).toBeUndefined()
      expect(await hostReportDirectory(plain)).toBeUndefined()
      await chmod(directory, 0o775)
      expect(await hostReportDirectory(directory)).toBeUndefined()
      await chmod(directory, 0o757)
      expect(await hostReportDirectory(directory)).toBeUndefined()
    })
  })

  describe('listHostReportIds', () => {
    it('lists the host ids of the report files only, sorted', async () => {
      await put('host-b', '{}')
      await put('host-a', '{}')
      await writeFile(join(directory, 'tenant-one.json'), '{}')
      await writeFile(join(directory, 'host-release.Bad_Id.json'), '{}')
      await writeFile(join(directory, 'host-release.host-c.json.tmp'), '{}')
      expect(await listHostReportIds(directory)).toEqual({ ids: ['host-a', 'host-b'], truncated: false })
    })
    it('stops at the file cap', async () => {
      for (let index = 0; index < HOST_REPORT_MAX_FILES + 3; index += 1) await put(`host-${String(index).padStart(2, '0')}`, '{}')
      const { ids, truncated } = await listHostReportIds(directory)
      expect(ids).toHaveLength(HOST_REPORT_MAX_FILES)
      expect(ids[0]).toBe('host-00')
      expect(truncated).toBe(true)
    })
    it('is not truncated at exactly the cap', async () => {
      for (let index = 0; index < HOST_REPORT_MAX_FILES; index += 1) await put(`host-${String(index).padStart(2, '0')}`, '{}')
      expect(await listHostReportIds(directory)).toMatchObject({ truncated: false })
    })
    it('never lists the ids of the backup evidence files that share the directory', async () => {
      await put('host-1', '{}')
      await put('drill', '{}')
      await put('watch', '{}')
      expect(await listHostReportIds(directory)).toEqual({ ids: ['host-1'], truncated: false })
      await put('drill', JSON.stringify(file('drill')))
      expect(await readHostReport(directory, 'drill')).toBeNull()
    })
  })

  describe('readHostReport', () => {
    it('reads a valid report', async () => {
      await put('host-1', JSON.stringify(file('host-1')))
      expect(await readHostReport(directory, 'host-1')).toEqual(hostReleaseFileSchema.parse(file('host-1')))
    })
    it('returns null for a missing file, a bad host id, invalid JSON, a contract violation and a report that names another host', async () => {
      await put('host-1', '{not json')
      await put('host-2', JSON.stringify({ ...file('host-2'), extra: 1 }))
      await put('host-3', JSON.stringify(file('host-other')))
      expect(await readHostReport(directory, 'absent')).toBeNull()
      expect(await readHostReport(directory, '../host-1')).toBeNull()
      for (const id of ['host-1', 'host-2', 'host-3']) expect(await readHostReport(directory, id)).toBeNull()
    })
    it('returns null for an oversize file, even one that parses', async () => {
      await put('host-1', JSON.stringify({ ...file('host-1'), padding: 'x'.repeat(HOST_REPORT_MAX_BYTES) }))
      expect(await readHostReport(directory, 'host-1')).toBeNull()
    })
    it('returns null for a group- or world-writable file', async () => {
      await put('host-1', JSON.stringify(file('host-1')), 0o664)
      await put('host-2', JSON.stringify(file('host-2')), 0o646)
      expect(await readHostReport(directory, 'host-1')).toBeNull()
      expect(await readHostReport(directory, 'host-2')).toBeNull()
    })
    it('returns null for a symbolic link and for a file with a second hard link', async () => {
      const target = join(directory, 'real.json')
      await writeFile(target, JSON.stringify(file('host-1')), { mode: 0o644 })
      await symlink(target, join(directory, hostReportFileName('host-1')))
      const linked = await put('host-2', JSON.stringify(file('host-2')))
      await link(linked, join(directory, 'second-name.json'))
      expect(await readHostReport(directory, 'host-1')).toBeNull()
      expect(await readHostReport(directory, 'host-2')).toBeNull()
    })
    it('returns null for a FIFO without blocking', async () => {
      execFileSync('mkfifo', [join(directory, hostReportFileName('host-1'))])
      expect(await readHostReport(directory, 'host-1')).toBeNull()
    })
  })
})

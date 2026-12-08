import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { mkdtemp, readdir, readFile, rm, stat, unlink, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

// The directory sync after the rename is the one step the real filesystem will not fail on request, so the module's `open` is
// wrapped; `unlink` is wrapped the same way for a lock marker the service cannot remove.
const failures = vi.hoisted(() => ({ directoryOpens: false, directory: '', lockUnlink: false }))
vi.mock('node:fs/promises', async (importOriginal) => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  const pass = <T extends unknown[]>(name: 'open' | 'unlink') => ((path: string, ...rest: unknown[]) =>
    ((name === 'open' && failures.directoryOpens && String(path) === failures.directory) || (name === 'unlink' && failures.lockUnlink && String(path).endsWith('.writer-lock'))
      ? Promise.reject(new Error('EIO')) : (actual[name] as (...args: unknown[]) => unknown)(path, ...rest))) as typeof actual[typeof name]
  return { ...actual, open: pass('open'), unlink: pass('unlink') }
})
const state = failures
const { replaceProviderFile, withProviderFileLock } = await import('../ai-provider/store.js')

describe('replacing the platform provider file', () => {
  let dir: string
  let path: string
  beforeEach(async () => { dir = await mkdtemp(join(tmpdir(), 'ai-provider-file-')); path = join(dir, 'platform-provider.json'); state.directory = dir; state.directoryOpens = false })
  afterEach(async () => { state.directoryOpens = false; state.lockUnlink = false; await rm(dir, { recursive: true, force: true }) })

  it('replaces the content atomically in mode 640 and hands back a function that restores the previous content', async () => {
    await writeFile(path, 'old')
    const restore = await replaceProviderFile(path, 'new')
    expect(await readFile(path, 'utf8')).toBe('new')
    expect((await stat(path)).mode & 0o777).toBe(0o640)
    await restore()
    expect(await readFile(path, 'utf8')).toBe('old')
    expect(await readdir(dir)).toEqual(['platform-provider.json'])
  })

  it('fences another writer until a failed save has finished restoring its file', async () => {
    await writeFile(path, 'previous')
    let changed!: () => void, resume!: () => void
    const changedFile = new Promise<void>(resolve => { changed = resolve })
    const resumeRollback = new Promise<void>(resolve => { resume = resolve })
    const failed = withProviderFileLock(path, async () => {
      const restore = await replaceProviderFile(path, 'failed save')
      changed()
      await resumeRollback
      await restore()
    })
    await changedFile
    try {
      await expect(withProviderFileLock(path, () => replaceProviderFile(path, 'next save'))).rejects.toThrow('provider_file_lock_unavailable')
      expect(await readFile(path, 'utf8')).toBe('failed save')
    } finally { resume(); await failed }
    expect(await readFile(path, 'utf8')).toBe('previous')
    await withProviderFileLock(path, () => replaceProviderFile(path, 'next save'))
    expect(await readFile(path, 'utf8')).toBe('next save')
    expect(await readdir(dir)).toEqual(['platform-provider.json'])
  })

  it('never lets a lock that cannot be released decide the outcome of the save', async () => {
    const lock = `${path}.writer-lock`
    const logged = vi.spyOn(console, 'error').mockImplementation(() => {})
    let restore!: () => Promise<void>
    try {
      // The action's own failure is the one reported.
      state.lockUnlink = true
      await expect(withProviderFileLock(path, async () => { throw new Error('save failed') })).rejects.toThrow('save failed')
      expect(await readdir(dir)).toEqual(['platform-provider.json.writer-lock'])
      state.lockUnlink = false
      await unlink(lock)
      // A committed save is reported as saved. Its marker stays, is named in the log, and blocks the next writer.
      state.lockUnlink = true
      restore = await withProviderFileLock(path, () => replaceProviderFile(path, 'committed'))
      expect(await readFile(path, 'utf8')).toBe('committed')
      expect(await readdir(dir)).toEqual(['platform-provider.json', 'platform-provider.json.writer-lock'])
      await expect(withProviderFileLock(path, () => replaceProviderFile(path, 'next'))).rejects.toThrow('provider_file_lock_unavailable')
      expect(logged).toHaveBeenCalledTimes(2)
      expect(logged).toHaveBeenLastCalledWith(expect.stringContaining('ai_platform_provider_lock_stale'), lock)
    } finally { state.lockUnlink = false; logged.mockRestore() }
    // Once the operator has removed the marker by hand, writing works again.
    await unlink(lock)
    await restore()
    expect(await readdir(dir)).toEqual([])
  })

  it('removes the file on restore when there was none before', async () => {
    const restore = await replaceProviderFile(path, 'new')
    await restore()
    expect(await readdir(dir)).toEqual([])
  })

  it('puts the previous content back and rethrows when the directory sync after the rename fails', async () => {
    await writeFile(path, 'old')
    state.directoryOpens = true
    await expect(replaceProviderFile(path, 'new')).rejects.toThrow('EIO')
    state.directoryOpens = false
    expect(await readFile(path, 'utf8')).toBe('old')
    expect(await readdir(dir)).toEqual(['platform-provider.json'])
  })

  it('leaves no file behind when the first write fails after the rename', async () => {
    state.directoryOpens = true
    await expect(replaceProviderFile(path, 'new')).rejects.toThrow('EIO')
    state.directoryOpens = false
    expect(await readdir(dir)).toEqual([])
  })
})

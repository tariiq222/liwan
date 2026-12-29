import { mkdtemp, readFile, writeFile, access, stat } from 'node:fs/promises'
import { spawn } from 'node:child_process'
import { once } from 'node:events'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import * as fs from 'node:fs/promises'
import { expect, it, vi } from 'vitest'
import { withPublicationLock, beginPublication, completePublication } from './registry-publisher.js'

// Preserve real filesystem effects but expose a configurable pause point.
vi.mock('node:fs/promises', async importOriginal => {
  const actual = await importOriginal<typeof import('node:fs/promises')>()
  return { ...actual, rename: vi.fn(actual.rename), chmod: vi.fn(actual.chmod) }
})

it('excludes recovery until a paused publisher relinquishes the filesystem lock', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-lock-')), 'registry.json')
  let release!: () => void
  let entered!: () => void
  const started = new Promise<void>(resolve => { entered = resolve })
  const paused = new Promise<void>(resolve => { release = resolve })
  const first = withPublicationLock(path, async () => { entered(); await paused })
  await started
  try { await expect(withPublicationLock(path, async () => { throw Error('must_not_enter') })).rejects.toThrow('registry_lock_unavailable') }
  finally { release(); await first }
  await expect(withPublicationLock(path, async () => 'next')).resolves.toBe('next')
})
it('does not steal a leftover filesystem lock based on age', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-lock-')), 'registry.json')
  await writeFile(`${path}.publisher-lock`, 'crashed publisher evidence')
  await expect(withPublicationLock(path, async () => 'unsafe')).rejects.toThrow('registry_lock_unavailable')
  expect(await readFile(`${path}.publisher-lock`, 'utf8')).toBe('crashed publisher evidence')
})
it('keeps lock and pending barrier after a real publisher process crash', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-crash-')), 'registry.json')
  const moduleUrl = new URL('./registry-publisher.ts', import.meta.url).href
  const child = spawn(process.execPath, ['--input-type=module', '-e', `
    import { withPublicationLock, beginPublication } from ${JSON.stringify(moduleUrl)};
    await withPublicationLock(process.argv[1], async () => {
      await beginPublication(process.argv[1], 1); process.send('ready');
      setInterval(() => {}, 1000); await new Promise(() => {});
    });
  `, path], { stdio: ['ignore', 'ignore', 'pipe', 'ipc'] })
  let stderr = ''; child.stderr!.on('data', bytes => { stderr += bytes })
  const exited = once(child, 'exit')
  let timer: ReturnType<typeof setTimeout> | undefined
  try {
    await Promise.race([
      once(child, 'message'),
      exited.then(() => { throw Error('publisher_exited:' + stderr) }),
      new Promise((_, reject) => { timer = setTimeout(() => reject(Error('publisher_start_timeout')), 5000) }),
    ])
    // The parent is a separate OS process competing with the live child.
    await expect(withPublicationLock(path, async () => 'must_not_enter')).rejects.toThrow('registry_lock_unavailable')
    await access(`${path}.pending`)
    child.kill('SIGKILL'); await exited
    await access(`${path}.publisher-lock`); await access(`${path}.pending`)
    await expect(withPublicationLock(path, async () => 'unsafe')).rejects.toThrow('registry_lock_unavailable')
  } finally {
    clearTimeout(timer)
    if (child.exitCode === null && child.signalCode === null) child.kill('SIGKILL')
    await exited
  }
}, 10000)
it('releases live-process ownership after publication fails without removing the pending barrier', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-failure-')), 'registry.json')
  await expect(withPublicationLock(path, async () => {
    await beginPublication(path, 1)
    await completePublication(path, { invalid: 1n })
  })).rejects.toThrow()
  await access(`${path}.pending`)
  await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
  await withPublicationLock(path, () => completePublication(path, { revision: 1 }))
  expect(JSON.parse(await readFile(path,'utf8'))).toEqual({ revision: 1 })
})
it('excludes a competing publisher after rename but before clearing the barrier', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-rename-')), 'registry.json')
  let release!: () => void, renamed!: () => void
  const reached = new Promise<void>(resolve => { renamed = resolve })
  const paused = new Promise<void>(resolve => { release = resolve })
  const original = (await vi.importActual<typeof import('node:fs/promises')>('node:fs/promises')).rename
  const spy = vi.spyOn(fs, 'rename').mockImplementation(async (source, target) => {
    await original(source, target)
    if (target === path) { renamed(); await paused }
  })
  const active = withPublicationLock(path, async () => {
    await beginPublication(path, 1)
    await completePublication(path, { revision: 2 })
  })
  try {
    await Promise.race([reached, active.then(() => { throw Error('pause_not_reached') })])
    expect(JSON.parse(await readFile(path, 'utf8'))).toEqual({ revision: 2 })
    await access(`${path}.pending`)
    await expect(withPublicationLock(path, async () => completePublication(path, { revision: 1 }))).rejects.toThrow('registry_lock_unavailable')
    await access(`${path}.pending`)
  } finally { release(); await active; spy.mockRestore() }
  await expect(access(`${path}.pending`)).rejects.toThrow()
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual({ revision: 2 })
})
it('persists a barrier before replacing the snapshot and clears it only after publication', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-')), 'registry.json')
  await writeFile(path, 'old')
  await beginPublication(path, 1)
  expect(await readFile(path, 'utf8')).toBe('old')
  await access(`${path}.pending`)
  await completePublication(path, { revision: 2 })
  expect(JSON.parse(await readFile(path, 'utf8'))).toEqual({ revision: 2 })
  await expect(access(`${path}.pending`)).rejects.toThrow()
})
it('records the revision being published in the barrier and refuses an invalid one without creating it', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-')), 'registry.json')
  for (const revision of [0, -1, 1.5, Number.NaN, Number.MAX_SAFE_INTEGER + 1]) {
    await expect(beginPublication(path, revision)).rejects.toThrow('registry_revision_invalid')
    await expect(access(`${path}.pending`)).rejects.toThrow()
  }
  await beginPublication(path, 7)
  expect(JSON.parse(await readFile(`${path}.pending`, 'utf8'))).toEqual({ snapshotRevision: 7 })
})
it('retains the barrier on snapshot serialization failure', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-')), 'registry.json')
  await writeFile(path, 'old')
  await beginPublication(path, 1)
  await expect(completePublication(path, { revision: 2n })).rejects.toThrow()
  await access(`${path}.pending`)
  expect(await readFile(path, 'utf8')).toBe('old')
})
it('refuses a second mutation while previous publication is unresolved', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-')), 'registry.json')
  await beginPublication(path, 1)
  await expect(beginPublication(path, 1)).rejects.toThrow()
  await access(`${path}.pending`)
})
it('publishes a world-readable registry even under a restrictive umask', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-')), 'registry.json')
  const previous = process.umask(0o077)
  try {
    await beginPublication(path, 1)
    await completePublication(path, { revision: 1 })
  } finally { process.umask(previous) }
  expect((await stat(path)).mode & 0o777).toBe(0o644)
})
it('sets the registry directory readable for the other users, whatever mode it was created with', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'liwan-publish-dir-'))
  const path = join(directory, 'registry.json')
  for (const mode of [0o750, 0o700, 0o755]) {
    await fs.chmod(directory, mode)
    await withPublicationLock(path, async () => {
      expect((await stat(directory)).mode & 0o777).toBe(0o755)
    })
  }
})
it('refuses explicitly when the registry directory mode cannot be set by this process', async () => {
  const directory = await mkdtemp(join(tmpdir(), 'liwan-publish-dir-'))
  const path = join(directory, 'registry.json')
  await fs.chmod(directory, 0o700)
  for (const code of ['EPERM', 'EACCES']) {
    vi.mocked(fs.chmod).mockRejectedValueOnce(Object.assign(new Error(`${code}: operation not permitted`), { code }))
    await expect(withPublicationLock(path, async () => 'must_not_enter')).rejects.toThrow('registry_dir_mode_unavailable')
    await expect(access(`${path}.publisher-lock`)).rejects.toThrow()
  }
  vi.mocked(fs.chmod).mockRejectedValueOnce(Object.assign(new Error('EIO'), { code: 'EIO' }))
  await expect(withPublicationLock(path, async () => 'must_not_enter')).rejects.toThrow('EIO')
})

it('keeps a new snapshot invisible when final authority is revoked during staging', async () => {
  const path = join(await mkdtemp(join(tmpdir(), 'liwan-publish-authority-')), 'registry.json')
  await writeFile(path, JSON.stringify({ revision: 1 }))
  await beginPublication(path, 2)
  let checks = 0
  await expect(completePublication(path, { revision: 2 }, async () => {
    if (++checks === 2) throw Error('founding_execution_expired')
  })).rejects.toThrow('founding_execution_expired')
  await access(`${path}.pending`)
})

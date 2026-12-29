import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { READ_ROUTES } from '../read/index.js'
import { PLATFORM_ROUTES } from '../routes.js'

// The platform API only withdraws a deletion on the customer's behalf. It never starts or confirms one, and it never restores a workspace.
// The break-glass CLI (`src/admin-cli`) has the same limit: it withdraws a deletion and never starts, confirms or restores one,
// and neither queues work of its own (`enqueue(`, `enqueueSharedJob`): both ask for a stuck shared job's recovery or abandonment only.
// The one exception is `requestWorkspaceBackup`, which takes no operation and can queue nothing but a workspace's backup.
const FORBIDDEN: [name: string, pattern: RegExp][] = [
  ...['requestDeletion', 'confirmDeletion', 'restorePublication', 'requestRestorePublication', 'approveOdooRestore', 'runTenantDeletions', 'markDueDeletions', 'enqueueSharedJob']
    .map((name): [string, RegExp] => [name, new RegExp(`\\b${name}\\b`)]),
  ['enqueue(', /\benqueue\s*\(/],
]
const platformRoot = join(import.meta.dirname, '..')
const cliRoot = join(import.meta.dirname, '../../admin-cli')

const sources = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
  const path = join(dir, entry.name)
  if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sources(path)
  return entry.name.endsWith('.ts') ? [path] : []
})

describe('the platform API and the break-glass CLI cannot start a deletion, restore a workspace or queue work', () => {
  const files = [...sources(platformRoot), ...sources(cliRoot)]

  it('scans the platform and CLI sources', () => {
    expect(files.some(file => file.startsWith(platformRoot))).toBe(true)
    expect(files.some(file => file.startsWith(cliRoot))).toBe(true)
  })

  it.each(FORBIDDEN)('no platform or CLI source imports or names %s', (_name, pattern) => {
    expect(files.filter(file => pattern.test(readFileSync(file, 'utf8')))).toEqual([])
  })

  it('the one entry that queues work is the workspace backup, named by its own route file alone', () => {
    const naming = (pattern: RegExp) => files.filter(file => pattern.test(readFileSync(file, 'utf8')))
    const route = join(platformRoot, 'workspace-backup.ts')
    expect(naming(/\brequestWorkspaceBackup\b/)).toEqual([route])
    expect(naming(/shared\/workspace-backup\.js/)).toEqual([route])
    expect(naming(/\bINSERT\s+INTO\s+shared_jobs\b/i)).toEqual([])
  })

  it('no platform or CLI source imports a module whose path contains restore', () => {
    expect(files.filter(file => /\b(?:from|import)\s*\(?\s*['"][^'"]*restore[^'"]*['"]/i.test(readFileSync(file, 'utf8')))).toEqual([])
  })

  it('no route matches a request, a confirmation, the bare deletion path or anything restoring', () => {
    const id = '6f1c3d8e-0000-4000-8000-000000000002'
    const paths = ['deletion/request', 'deletion/confirm', 'deletion', 'deletion/', 'restore', 'deletion/restore', 'restore/approve', 'deletion/withdraw/restore'].map(tail => `/v1/platform/workspaces/${id}/${tail}`)
    for (const route of PLATFORM_ROUTES) {
      expect(paths.filter(path => route.pattern.test(path)), route.name).toEqual([])
      expect(route.pattern.source.toLowerCase()).not.toContain('restore')
    }
  })

  it('the routes that write are exactly these; every other route is a read', () => {
    // The reads mounted beside the action they belong to, not from `read/`.
    const reads = new Set([...READ_ROUTES.map(route => route.name), 'workspaces.suspension', 'workspaces.deletion.state', 'workspaces.operations_switch', 'workspaces.backup.state', 'workspaces.admin_login.preview', 'ai_provider.get', 'ai_provider.presets'])
    expect(PLATFORM_ROUTES.map(route => route.name).filter(name => !reads.has(name)).sort()).toEqual([
      'workspaces.deletion.withdraw', 'operations.recover', 'operations.abandon', 'workspaces.suspend', 'workspaces.resume', 'workspaces.operations_switch.set', 'workspaces.backup.start',
      'workspaces.admin_login.change', 'workspaces.invitation.resend', 'workspaces.support.issue', 'workspaces.support.check',
      'demos.extend', 'demos.drop',
      'ai_provider.save', 'ai_provider.models', 'ai_provider.test', 'ai_provider.redeliver',
    ].sort())
  })
})

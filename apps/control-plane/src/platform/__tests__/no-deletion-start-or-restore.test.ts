import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { READ_ROUTES } from '../read/index.js'
import { PLATFORM_ROUTES } from '../routes.js'

// The platform API only withdraws a deletion on the customer's behalf. It never starts or confirms one, and it never restores a workspace.
const FORBIDDEN_NAMES = ['requestDeletion', 'confirmDeletion', 'restorePublication', 'requestRestorePublication', 'approveOdooRestore', 'runTenantDeletions', 'markDueDeletions']
const platformRoot = join(import.meta.dirname, '..')

const sources = (dir: string): string[] => readdirSync(dir, { withFileTypes: true }).flatMap(entry => {
  const path = join(dir, entry.name)
  if (entry.isDirectory()) return entry.name === '__tests__' ? [] : sources(path)
  return entry.name.endsWith('.ts') ? [path] : []
})

describe('the platform API cannot start a deletion or restore a workspace', () => {
  const files = sources(platformRoot)

  it('scans the platform sources', () => {
    expect(files.length).toBeGreaterThan(0)
  })

  it.each(FORBIDDEN_NAMES)('no platform source imports or names %s', name => {
    expect(files.filter(file => new RegExp(`\\b${name}\\b`).test(readFileSync(file, 'utf8')))).toEqual([])
  })

  it('no platform source imports a module whose path contains restore', () => {
    expect(files.filter(file => /\bfrom\s+['"][^'"]*restore[^'"]*['"]/i.test(readFileSync(file, 'utf8')))).toEqual([])
  })

  it('no route matches a request, a confirmation, the bare deletion path or anything restoring', () => {
    const id = '6f1c3d8e-0000-4000-8000-000000000002'
    const paths = ['deletion/request', 'deletion/confirm', 'deletion', 'deletion/', 'restore', 'deletion/restore', 'restore/approve', 'deletion/withdraw/restore'].map(tail => `/v1/platform/workspaces/${id}/${tail}`)
    for (const route of PLATFORM_ROUTES) {
      expect(paths.filter(path => route.pattern.test(path)), route.name).toEqual([])
      expect(route.pattern.source.toLowerCase()).not.toContain('restore')
    }
  })

  it('the one route that writes withdraws; every other route is a read model', () => {
    const reads = new Set(READ_ROUTES.map(route => route.name))
    expect(PLATFORM_ROUTES.map(route => route.name).filter(name => !reads.has(name))).toEqual(['workspaces.deletion.withdraw'])
  })
})

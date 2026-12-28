import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { dirname, join, relative, resolve } from 'node:path'
import ts from 'typescript'
import { describe, expect, it, vi } from 'vitest'
import { appManifests, manifestForPath } from '../manifests'
import type { AppSearchApi } from '../types'

const evaluated = vi.hoisted(() => ({ leave: 0 }))
vi.mock('../../composables/useHrLeave', () => {
  evaluated.leave += 1
  return { HR_LEAVE_PENDING_STATES: ['confirm', 'validate1'] }
})

const modulesRoot = resolve(__dirname, '..')
const appRoot = resolve(modulesRoot, '..')

/** Follow executable static imports only; a dynamic import is the intended boundary. */
function startupFiles(): string[] {
  const seen = new Set<string>()
  function visit(file: string) {
    if (seen.has(file)) return
    seen.add(file)
    const source = ts.createSourceFile(file, readFileSync(file, 'utf8'), ts.ScriptTarget.Latest, true)
    for (const statement of source.statements) {
      if (!ts.isImportDeclaration(statement) && !ts.isExportDeclaration(statement)) continue
      if (ts.isImportDeclaration(statement)) {
        if (statement.importClause?.isTypeOnly) continue
        const clause = statement.importClause
        if (clause?.namedBindings && ts.isNamedImports(clause.namedBindings)
          && !clause.name && clause.namedBindings.elements.every(binding => binding.isTypeOnly)) continue
      } else {
        if (statement.isTypeOnly || !statement.moduleSpecifier) continue
        if (statement.exportClause && ts.isNamedExports(statement.exportClause)
          && statement.exportClause.elements.every(binding => binding.isTypeOnly)) continue
      }
      const specifier = (statement.moduleSpecifier as ts.StringLiteral).text
      const path = specifier.startsWith('.') ? resolve(dirname(file), specifier)
        : /^(?:@|~)\//.test(specifier) ? resolve(appRoot, specifier.slice(2)) : null
      if (!path) continue
      if (path.endsWith('.vue')) { seen.add(path); continue }
      const target = [path, `${path}.ts`, `${path}.js`, join(path, 'index.ts')]
        .find(candidate => /\.(?:ts|js)$/.test(candidate) && existsSync(candidate))
      if (target && target.startsWith(appRoot)) visit(target)
    }
  }
  for (const name of readdirSync(modulesRoot)) {
    const file = join(modulesRoot, name, 'manifest.ts')
    if (existsSync(file)) visit(file)
  }
  return [...seen].map(file => relative(appRoot, file)).sort()
}

describe('application startup boundary', () => {
  it('serves routing and provider metadata before evaluating an off-route feature implementation', async () => {
    expect(manifestForPath('/hr/leave/7')?.id).toBe('hr')
    const provider = appManifests.find(manifest => manifest.id === 'hr')!.attention!
      .find(entry => entry.id === 'hr-leave-approvals')!
    expect(provider.capability).toBe('hr.leave.read')
    expect(evaluated.leave).toBe(0)
    const api = vi.fn(async () => ({ items: [], total: 0 }))
    expect(await provider.load(api as unknown as AppSearchApi, key => key)).toEqual([])
    expect(evaluated.leave).toBe(1)
    expect(api).toHaveBeenCalledOnce()
  })

  it('keeps every discovered application loader behind a dynamic import', () => {
    const files = startupFiles()
    expect(files.filter(file => file.endsWith('Loaders.ts'))).toEqual([])
    expect(files.filter(file => file.endsWith('.vue'))).toEqual([])
    expect(files.filter(file => /composables\/.*\/use[A-Z]|composables\/use[A-Z]/.test(file))).toEqual([])
    expect(files.filter(file => /(?:projectOptions|fetchAllRecordOptions)\.ts$/.test(file))).toEqual([])
  })

  it('keeps schemas out of synchronous search, picker, personal, summary and attention entries', () => {
    for (const file of startupFiles().filter(file => /\/(?:search|recordPicker|personal|summary|attention)\.ts$/.test(file))) {
      const source = ts.createSourceFile(file, readFileSync(join(appRoot, file), 'utf8'), ts.ScriptTarget.Latest, true)
      const contracts = source.statements.filter(statement => ts.isImportDeclaration(statement)
        && !statement.importClause?.isTypeOnly
        && (statement.moduleSpecifier as ts.StringLiteral).text === '@liwan/contracts')
      expect(contracts, file).toEqual([])
    }
  })
})

import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { describe, expect, it } from 'vitest'
import * as client from '../sessionTeardown'

type Registry = typeof client

// Loads the module with `import.meta.server` fixed, since Nuxt only defines it at build time.
function loadRegistry(server: boolean): Registry {
  const source = readFileSync(new URL('../sessionTeardown.ts', import.meta.url), 'utf8')
    .replaceAll('import.meta.server', String(server))
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022, module: ts.ModuleKind.CommonJS } }).outputText
  const module = { exports: {} as Registry }
  new Function('module', 'exports', code)(module, module.exports)
  return module.exports
}

describe('session teardown registry', () => {
  it('registers nothing during SSR and returns a harmless unsubscribe', () => {
    const registry = loadRegistry(true)
    const unregister = registry.registerSessionTeardown({ teardown: () => {}, restore: () => {} })
    expect(registry.hasSessionTeardown()).toBe(false)
    expect(() => unregister()).not.toThrow()
  })

  it('registers and unregisters on the client', () => {
    const registry = loadRegistry(false)
    const unregister = registry.registerSessionTeardown(() => {})
    expect(registry.hasSessionTeardown()).toBe(true)
    unregister()
    expect(registry.hasSessionTeardown()).toBe(false)
  })
})

import { readFileSync } from 'node:fs'
import ts from 'typescript'
import { ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'

function run(file: string, me: unknown, flag: unknown = 'true') {
  const useMe = vi.fn(() => ({ me: ref(me) }))
  const bindings = {
    defineNuxtRouteMiddleware: (handler: unknown) => handler,
    useMe,
    useRuntimeConfig: () => ({ public: { customerCommercialEnabled: flag } }),
    createError: (input: object) => input,
    abortNavigation: (error: object) => error,
  }
  const source = readFileSync(new URL(`../${file}`, import.meta.url), 'utf8').replace('export default', 'return')
  const code = ts.transpileModule(source, { compilerOptions: { target: ts.ScriptTarget.ES2022 } }).outputText
  const guard = new Function(...Object.keys(bindings), code)(...Object.values(bindings)) as () => { statusCode: number } | undefined
  return { result: guard(), useMe }
}
const session = (is_demo: boolean, mode = 'saas') => ({ platform: { is_demo }, commercial: { mode } })

describe('the quote page of a demo', () => {
  it('opens in a demo', () => expect(run('demo.ts', session(true)).result).toBeUndefined())
  it.each([
    ['outside a demo', session(false)],
    ['in non_saas', session(true, 'non_saas')],
    ['with no session', null],
  ])('is 404 %s', (_case, me) => expect(run('demo.ts', me).result).toMatchObject({ statusCode: 404 }))
})

describe('the customer commercial pages', () => {
  it('open with the feature on, outside a demo and for an anonymous visitor, without asking who they are', () => {
    for (const me of [session(false), null]) {
      const view = run('customerCommercial.ts', me)
      expect(view.result).toBeUndefined()
      expect(view.useMe).toHaveBeenCalledWith({ immediate: false })
    }
  })
  it('are 404 in a demo, and with the feature off', () => {
    expect(run('customerCommercial.ts', session(true)).result).toMatchObject({ statusCode: 404 })
    expect(run('customerCommercial.ts', session(false), false).result).toMatchObject({ statusCode: 404 })
  })
})

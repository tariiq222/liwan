import {readFileSync} from 'node:fs'
import {resolve} from 'node:path'
import {compileScript,parse} from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import {afterAll,beforeAll} from 'vitest'

/**
 * Run a component's `<script setup>` with the names it imports supplied by the test, so one state
 * value or handler can be driven directly. Imports are dropped, `bindings` stands in for them, and
 * the template is not rendered: what the test asserts is the state and behaviour the script exposes.
 */
export function loadSetup(directory: string, file: string, id: string, bindings: Record<string, unknown>, props: Record<string, unknown>) {
  const filename = resolve(directory, file)
  const script = compileScript(parse(readFileSync(filename, 'utf8'), {filename}).descriptor, {id}).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')
    .replace('export default', 'return')
  const code = ts.transpileModule(script, {compilerOptions: {target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None}}).outputText
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const scope = Vue.effectScope()
  const state = scope.run(() => component.setup(props, {emit: () => {}, expose: () => {}}))
  return {state, stop: () => scope.stop()}
}

/**
 * Pin the suite's zone to a UTC+3 wall clock: a deadline must be written as the picked local day,
 * which is only observable where the local day differs from the UTC one.
 */
export function useRiyadhTimezone() {
  const original = process.env.TZ
  beforeAll(() => { process.env.TZ = 'Asia/Riyadh' })
  afterAll(() => {
    if (original === undefined) delete process.env.TZ
    else process.env.TZ = original
  })
}

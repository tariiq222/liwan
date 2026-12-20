import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'

const root = resolve(import.meta.dirname, '../../../..')

/** A page's own `<script setup>` run with the Nuxt auto-imports and the page's imports supplied as `bindings`; returns what its `setup` exposes. */
export async function loadPageScript(file: string, bindings: Record<string, unknown>) {
  const filename = resolve(root, file)
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'page-script' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const all = { _defineComponent: Vue.defineComponent, _withAsyncContext: (fn: () => unknown) => [fn(), () => {}], ref: Vue.ref, computed: Vue.computed, definePageMeta: () => {}, ...bindings }
  const code = ts.transpileModule(script, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
  return await new Function(...Object.keys(all), code)(...Object.values(all)).setup({}, { expose: () => {} })
}

import { createRequire } from 'node:module'
import { fileURLToPath } from 'node:url'
import { runInNewContext } from 'node:vm'
import { build } from 'esbuild'
import { expect, it } from 'vitest'
import { z } from 'zod'

const require = createRequire(import.meta.url)

async function bundleContracts(exports: string[]) {
  const bundle = await build({
    stdin: {
      contents: `export { ${exports.join(', ')} } from '@liwan/contracts'`,
      resolveDir: fileURLToPath(new URL('..', import.meta.url)),
    },
    bundle: true,
    format: 'cjs',
    write: false,
    metafile: true,
    // Keep this check about our schema graph, independent of Zod's own bundle size.
    external: ['zod'],
  })
  const module = { exports: {} as Record<string, z.ZodType> }
  runInNewContext(bundle.outputFiles[0]!.text, { module, exports: module.exports, require })
  return { schemas: module.exports, modules: Object.keys(Object.values(bundle.metafile.outputs)[0]!.inputs) }
}

it('keeps a task schema usable without bundling unrelated contract pillars', async () => {
  const { schemas, modules } = await bundleContracts(['MyTaskSummarySchema'])
  const pillars = modules
    .filter(id => id.includes('packages/contracts/src/'))
    .map(id => id.split('packages/contracts/src/')[1]!.split('/')[0])

  expect(pillars).toContain('tasks')
  expect(pillars.filter(pillar => !['tasks', 'common', 'index.ts'].includes(pillar!))).toEqual([])
  expect(schemas.MyTaskSummarySchema!.safeParse({ total: 3, open: 2, overdue: 1, done: 1 }).success).toBe(true)
  expect(schemas.MyTaskSummarySchema!.safeParse({ total: -1, open: 2, overdue: 1, done: 1 }).success).toBe(false)
  expect(schemas.MyTaskSummarySchema!.safeParse({ total: 3, open: 2, overdue: 1, done: 1, extra: true }).success).toBe(false)
})

it('retains schema metadata and refinements when their contract is imported', async () => {
  const { schemas } = await bundleContracts(['CrmLeadReferenceWriteSchema'])
  const schema = schemas.CrmLeadReferenceWriteSchema!
  const body = { kind: 'external', id: '1', title: 'Reference', state: 'active', reported_at: '2026-12-26T12:00:00Z' }

  expect(schema.safeParse(body).success).toBe(true)
  expect(schema.safeParse({ ...body, title: 'x'.repeat(201) }).success).toBe(false)
  expect(schema.safeParse({ ...body, title: '\u202eReference' }).success).toBe(false)
  expect(z.toJSONSchema(schema, { unrepresentable: 'any' })).toMatchObject({
    properties: { title: { maxLength: 200 } },
  })
})

import { build } from 'esbuild'
import { builtinModules } from 'node:module'
import { createHash } from 'node:crypto'
import { mkdir, readFile, writeFile } from 'node:fs/promises'
import { fileURLToPath } from 'node:url'
import { resolve, dirname, relative } from 'node:path'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '../../..')
const output = resolve(root, 'deploy/demo/lab/dist')
await mkdir(output, { recursive: true })
const result = await build({
  absWorkingDir: root, entryPoints: ['deploy/demo/lab/runtime.ts'], outfile: `${output}/runtime.mjs`,
  bundle: true, platform: 'node', target: 'node22', format: 'esm', banner: { js: 'import { createRequire as labCreateRequire } from "node:module"; const require = labCreateRequire(import.meta.url);' }, packages: 'bundle',
  treeShaking: true, minifySyntax: true, metafile: true, write: false,
  define: { 'process.env.NODE_PG_FORCE_NATIVE': 'false' },
  plugins: [{ name: 'lab-no-native-pg', setup(build) {
    build.onResolve({ filter: /./ }, async args => {
      if (args.pluginData?.labResolved || args.path === 'pg-native') return
      const answer = await build.resolve(args.path, { resolveDir: args.resolveDir, kind: args.kind, pluginData: { labResolved: true } })
      if (answer.errors.length) return
      if (answer.path === resolve(root, 'apps/control-plane/src/demo/effect-runner.ts') || answer.path === resolve(root, 'apps/control-plane/src/commercial/vendor-alerts.ts')) return { path: resolve(root, 'deploy/demo/lab/restricted-adapters.ts'), sideEffects: false }
      if (args.path === '@liwan/commercial-contracts' && (args.importer.includes('/src/demo/') || args.importer.includes('/deploy/demo/lab/'))) return { path: resolve(root, 'packages/commercial-contracts/src/demo.ts'), sideEffects: false }
      if (answer.path.startsWith(root + '/apps/') || answer.path.startsWith(root + '/packages/')) return { ...answer, sideEffects: false }
    })
    build.onResolve({ filter: /^pg-native$/ }, () => ({ path: 'native-disabled', namespace: 'lab' }))
    build.onLoad({ filter: /.*/, namespace: 'lab' }, () => ({ contents: 'throw new Error("lab_native_pg_refused")', loader: 'js' }))
  } }],
})
const allowedControl = new Set([
  'db.ts', 'log-text.ts', 'service-nonces.ts', 'admin-auth/crypto.ts', 'shared/keyring.ts',
  'shared/registry-publisher.ts', 'shared/registry-store.ts', 'commercial/lifecycle.ts',
  'commercial/outbox.ts', 'commercial/customer-http.ts', 'commercial/mail-layout.ts',
  'public-site/contact-requests.ts',
])
const allowedDemo = new Set(['http.ts', 'scheduler.ts', 'worker.ts', 'intake.ts', 'service.ts', 'codes.ts', 'lead-delivery.ts', 'registry.ts', 'settings.ts', 'crypto.ts', 'mail.ts', 'alerts.ts', 'transitions.ts', 'crm-client.ts', 'crm-readiness.ts'])
const allowedContracts = new Set(['demo.ts', 'one-line.ts', 'server.ts', 'commercial/schemas.ts', 'commercial/catalog.ts', 'commercial/ai-topup.ts', 'commercial/entitlements.ts', 'commercial/plan-entitlements.ts', 'commercial/quotes.ts'])
const allowedPackages = new Set(['pg', 'pg-types', 'pg-int8', 'pg-connection-string', 'pg-protocol', 'pg-cloudflare', 'pgpass', 'pg-pool', 'postgres-array', 'postgres-date', 'postgres-interval', 'postgres-bytea', 'xtend', 'split2', 'zod'])
const [bundle] = Object.values(result.metafile.outputs)
const contributing = Object.entries(bundle.inputs).filter(([, item]) => item.bytesInOutput > 0).map(([path]) => path)
for (const path of contributing) {
  if (path.startsWith('apps/control-plane/src/')) {
    const local = path.slice('apps/control-plane/src/'.length)
    if (!(local.startsWith('demo/') && allowedDemo.has(local.slice('demo/'.length))) && !allowedControl.has(local)) throw new Error(`lab_bundle_source_refused: ${path}`)
  } else if (path.startsWith('packages/commercial-contracts/src/')) {
    if (!allowedContracts.has(path.slice('packages/commercial-contracts/src/'.length))) throw new Error(`lab_bundle_contract_refused: ${path}`)
  } else if (path.startsWith('node_modules/')) {
    if (!allowedPackages.has(path.split('/')[1])) throw new Error(`lab_bundle_package_refused: ${path}`)
  } else if (!path.startsWith('deploy/demo/lab/') && !path.startsWith('packages/commercial-contracts/src/') && !path.startsWith('node_modules/') && !path.startsWith('lab:')) throw new Error(`lab_bundle_source_refused: ${path}`)
}
const builtins = new Set(builtinModules.map(name => name.replace(/^node:/, '')))
for (const imported of bundle.imports) if (imported.external && (!builtins.has(imported.path.replace(/^node:/, '')) || imported.path.replace(/^node:/, '') === 'child_process')) throw new Error(`lab_bundle_external_refused: ${imported.path}`)
for (const required of ['http.ts', 'scheduler.ts', 'worker.ts', 'intake.ts', 'service.ts', 'codes.ts', 'lead-delivery.ts', 'registry.ts', 'crm-readiness.ts']) {
  if (!contributing.includes(`apps/control-plane/src/demo/${required}`)) throw new Error(`lab_real_demo_module_missing: ${required}`)
}
const provenance = { schemaVersion: 1, labOnly: true, sha256: createHash('sha256').update(result.outputFiles[0].contents).digest('hex'),
  adapters: ['remote effect construction fails closed', 'vendor alert kind has no consumer'],
  sources: await Promise.all(contributing.filter(path => !path.startsWith('lab:')).map(async path => ({ path, sha256: createHash('sha256').update(await readFile(resolve(root, path))).digest('hex') }))),
}
await writeFile(`${output}/runtime.mjs`, result.outputFiles[0].contents)
await writeFile(`${output}/provenance.json`, JSON.stringify(provenance, null, 2))
await writeFile(`${output}/bundle-inputs.json`, JSON.stringify(result.metafile, null, 2))
console.log(`Built ${relative(root, output)}/runtime.mjs (${result.outputFiles[0].contents.length} bytes)`)

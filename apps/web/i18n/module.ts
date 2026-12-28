import { fileURLToPath } from 'node:url'
import { existsSync, readFileSync } from 'node:fs'
import { relative, resolve } from 'node:path'
import { addTemplate, addTypeTemplate, defineNuxtModule, getLayerDirectories, updateTemplates } from '@nuxt/kit'
import { discoverLocaleFiles } from '@liwan/ui/i18n/localeFiles.ts'
import { buildLocalePlan } from './routeLocalePlan'

export default defineNuxtModule({
  meta: { name: 'liwan-route-locales' },
  setup(_options, nuxt) {
    const localesDir = fileURLToPath(new URL('./locales', import.meta.url))
    const localeFiles = discoverLocaleFiles(localesDir)
    const layers = getLayerDirectories(nuxt)
    const aliases = { ...nuxt.options.alias }
    for (const layer of layers) {
      const packageFile = resolve(layer.root, 'package.json')
      if (!existsSync(packageFile)) continue
      const metadata = JSON.parse(readFileSync(packageFile, 'utf8')) as { name?: string }
      if (metadata.name) aliases[metadata.name] = layer.root
    }
    let components: Parameters<typeof buildLocalePlan>[0]['components'] = []
    let imports: Parameters<typeof buildLocalePlan>[0]['imports'] = []
    let plan: ReturnType<typeof buildLocalePlan> | undefined
    const currentPlan = () => plan ??= buildLocalePlan({ srcDir: nuxt.options.srcDir, localesDir, layerDirs: layers.map(layer => layer.app), components, imports, aliases })
    nuxt.hook('components:extend', discovered => { components = discovered })
    nuxt.hook('imports:extend', discovered => { imports = discovered })
    // Templates are generated after Nuxt has resolved components and imports.
    nuxt.hook('app:templates', () => { plan = undefined })
    nuxt.hook('pages:resolved', pages => {
      const visit = (list: typeof pages) => {
        for (const page of list) {
          if (page.file) {
            page.meta ??= {}
            page.meta.liwanLocalePage = relative(nuxt.options.srcDir, page.file).replaceAll('\\', '/')
          }
          if (page.children) visit(page.children)
        }
      }
      visit(pages)
    })
    const shells = Object.fromEntries(Object.keys(localeFiles).map(code => [code, addTemplate({
      filename: `liwan-i18n/${code}-shell.json`, write: true,
      getContents: () => JSON.stringify(currentPlan().shell[code]),
    }).dst]))
    const runtime = addTemplate({
      filename: 'liwan-i18n/route-locales.mjs', write: true,
      getContents() {
        const loaders = Object.values(currentPlan().files).flat().filter(file => !file.endsWith('/common.json')).map(file =>
          `${JSON.stringify(file.slice(0, -5))}: () => import(${JSON.stringify(resolve(localesDir, file))})`,
        )
        const shellLoaders = Object.entries(shells).map(([code, path]) => `${JSON.stringify(code)}: () => import(${JSON.stringify(path)})`)
        return `export const pages = ${JSON.stringify(currentPlan().pages)};\nexport const loaders = {${loaders.join(',\n')}};\nexport const shellLoaders = {${shellLoaders.join(',\n')}};\n`
      },
    })
    nuxt.options.alias['#liwan-route-locales'] = runtime.dst
    addTypeTemplate({
      filename: 'types/liwan-route-locales.d.ts',
      getContents: () => `declare module '#liwan-route-locales' {
  type Loader = () => Promise<{ default: Record<string, unknown> }>
  export const pages: Record<string, readonly string[]>
  export const loaders: Record<string, Loader>
  export const shellLoaders: Record<string, Loader>
}\n`,
    })
    nuxt.hook('builder:watch', async (_event, path) => {
      const absolute = resolve(nuxt.options.srcDir, path)
      if (layers.some(layer => absolute.startsWith(layer.app)) || absolute.startsWith(localesDir)) {
        await updateTemplates({ filter: template => template.filename?.startsWith('liwan-i18n/') === true })
      }
    })
  },
})

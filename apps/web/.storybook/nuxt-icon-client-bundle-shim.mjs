// Nuxt's icon module generates "#build/nuxt-icon-client-bundle" at build time
// from icon.clientBundle scanning; outside a real Nuxt build that template
// doesn't exist. @nuxt/icon's runtime calls this init() before ever checking
// its in-memory icon store (see loadIcon in dist/runtime/components/shared.js:
// "initClientBundle(_addIcon); const _icon = _getIcon(name); if (_icon) return
// _icon"), and only reaches for the network when the store still misses.
// Registering the whole installed @iconify-json/lucide collection up front
// through @iconify/vue's own addCollection (the same store api.iconify.design
// would otherwise be asked to fill) means every "lucide:*" lookup already
// hits, so no request ever leaves the browser — matching the app's own
// icon: { provider: 'none', fallbackToApi: false } in nuxt.config.ts, without
// touching that file.
import { addCollection } from '@iconify/vue'
import lucide from '@iconify-json/lucide/icons.json'

// Nuxt also declares two custom icon collections (packages/ui/nuxt.config.ts `sadu` and
// apps/web/nuxt.config.ts `liwan`); Vue-mode UIcon resolves icons through @iconify/vue, so their
// SVGs go into the same store. Otherwise custom icons such as the Sadu loading icon
// (`i-sadu-loader`, appConfig `ui.icons.loading`) and the inbox channel marks render empty here.
const customCollections = [
  { prefix: 'sadu', files: import.meta.glob('../../../packages/ui/app/assets/icons/*.svg', { query: '?raw', import: 'default', eager: true }) },
  { prefix: 'liwan', files: import.meta.glob('../app/assets/icons/*.svg', { query: '?raw', import: 'default', eager: true }) },
]

function svgToIcon(svg, path) {
  const match = /<svg\b([^>]*)>([\s\S]*?)<\/svg>/.exec(svg.replace(/<!--[\s\S]*?-->/g, '').trim())
  if (!match) throw new Error(`[liwan-storybook] no <svg> root in ${path}`)
  const attrs = match[1]
  const attr = (name) => new RegExp(`\\b${name}="([^"]+)"`).exec(attrs)?.[1]
  const viewBox = (attr('viewBox') ?? '').trim().split(/[\s,]+/).map(Number)
  const [left, top, width, height] = viewBox.length === 4 && viewBox.every(Number.isFinite) ? viewBox : [0, 0, 24, 24]
  // As Nuxt Icon's SVG conversion does, move the root's presentation attributes (fill="currentColor",
  // stroke…) onto a group around the body so the icon inherits the element's colour.
  const inherited = [...attrs.matchAll(/\b([\w:-]+)="([^"]*)"/g)]
    .filter(([, name]) => !(name.startsWith('xmlns') || name === 'viewBox' || name === 'width' || name === 'height'))
    .map(([, name, value]) => `${name}="${value}"`)
  const body = match[2].trim()
  return { body: inherited.length ? `<g ${inherited.join(' ')}>${body}</g>` : body, left, top, width, height }
}

let initialized = false

export function init() {
  if (initialized) return
  addCollection(lucide)
  for (const { prefix, files } of customCollections) {
    const icons = Object.fromEntries(Object.entries(files).map(([path, svg]) => [path.split('/').pop().replace(/\.svg$/, ''), svgToIcon(svg, path)]))
    addCollection({ prefix, icons })
  }
  initialized = true
}

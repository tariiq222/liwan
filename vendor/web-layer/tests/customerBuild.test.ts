import { readdirSync, readFileSync, statSync } from 'node:fs'
import { join, relative, sep } from 'node:path'
import { describe, expect, it } from 'vitest'

const root = join(__dirname, '..', '..', '..')
const SKIP = new Set(['node_modules', '.nuxt', '.output', '.data', 'dist', 'storybook-static', 'coverage', '.git'])
const SOURCE = /\.(ts|vue|mjs|js|json|md)$/

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    if (SKIP.has(name)) return []
    const full = join(dir, name)
    return statSync(full).isDirectory() ? walk(full) : SOURCE.test(name) ? [full] : []
  })
}

/** Everything under apps/ and packages/ except the two places that may know the platform shapes: the control plane and the contracts package. */
const customerSide = ['apps', 'packages'].flatMap(top => walk(join(root, top)))
  .filter(file => { const rel = relative(root, file).split(sep).join('/'); return !rel.startsWith('apps/control-plane/') && !rel.startsWith('packages/commercial-contracts/') })

describe('the customer build', () => {
  it('names the vendor layer only in the vendor-build stage of the web Dockerfile', () => {
    const dockerfile = readFileSync(join(root, 'apps', 'web', 'Dockerfile'), 'utf8')
    const stages = dockerfile.split(/^FROM /m).slice(1).map(text => ({ name: /\sAS (\S+)/i.exec(text.split('\n')[0]!)?.[1] ?? '', text }))
    for (const stage of stages) {
      const names = /web-layer|--extends/.test(stage.text.split('\n').filter(line => !line.trimStart().startsWith('#')).join('\n'))
      expect(names, `stage ${stage.name}`).toBe(stage.name === 'vendor-build')
    }
    expect(dockerfile).toContain('npm -w apps/web run build -- --extends ../../vendor/web-layer')
    expect(dockerfile).not.toContain('LIWAN_VENDOR_LAYER')
  })

  it('does not extend or mention the layer from the app\'s own Nuxt config', () => {
    const config = readFileSync(join(root, 'apps', 'web', 'nuxt.config.ts'), 'utf8')
    expect(config).not.toMatch(/web-layer|vendor-web-layer|platform-center|platformCenter/)
  })

  it('has no source outside the control plane and the contracts package that imports the platform shapes or names the centre\'s API', () => {
    const offenders = customerSide.filter(file => /@liwan\/commercial-contracts\/platform|api\/platform-center/.test(readFileSync(file, 'utf8')))
    expect(offenders.map(file => relative(root, file))).toEqual([])
  })

  it('has no web page, component, manifest or locale of the centre in the customer app', () => {
    const offenders = customerSide.map(file => relative(root, file).split(sep).join('/')).filter(rel => rel.startsWith('apps/web/') && /platform-center|platformCenter/.test(rel))
    expect(offenders).toEqual([])
  })
})

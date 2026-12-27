import { describe, expect, it } from 'vitest'
import { canReachPath } from '../../utils/accessPolicy'
import { activeManifests, appManifests, manifestForPath, settingsPartForPath, withManifests } from '../manifests'
import type { AppManifest, AppSettingsPage } from '../types'

function manifest(id: string, prefixes: string[], order = 10, settings?: AppSettingsPage): AppManifest {
  return {
    id, feature: `${id}.enabled`, routePrefixes: prefixes,
    rail: [{ id, labelKey: id, icon: 'i-lucide-circle', to: prefixes[0] ?? '/', order }],
    nav: [], settings,
  }
}
function page(to: string, scopes: Array<string | undefined>): AppSettingsPage {
  return {
    id: to, to, labelKey: to, icon: 'i-lucide-circle',
    parts: scopes.map((scope, index) => ({ id: `part-${index}`, labelKey: to, icon: 'i-lucide-circle', capability: 'pilot.items.read', within: scope })),
  }
}
function immutable(item: AppManifest): AppManifest {
  Object.freeze(item.routePrefixes)
  if (item.settings) {
    item.settings.parts.forEach(Object.freeze)
    Object.freeze(item.settings.parts)
    Object.freeze(item.settings)
  }
  return Object.freeze(item)
}

// The original scan is an independent oracle for ownership precedence, not access decisions.
function scanned(path: string) {
  const pathname = path.split(/[?#]/, 1)[0] ?? path
  const owns = (scope: string) => pathname === scope || pathname.startsWith(`${scope}/`)
  const list = activeManifests()
  const owner = list.find(item => item.routePrefixes.some(owns)) ?? null
  let settings: ReturnType<typeof settingsPartForPath> = null
  let length = -1
  for (const item of list) {
    const entry = item.settings
    if (!entry) continue
    const consider = (part: AppSettingsPage['parts'][number], scope: string) => {
      if (owns(scope) && scope.length > length) {
        settings = { manifest: item, page: entry, part }
        length = scope.length
      }
    }
    consider(entry.parts[0]!, entry.to)
    for (const part of entry.parts) {
      const scope = part.within ?? part.to
      if (scope) consider(part, scope)
    }
  }
  return { owner, settings }
}

describe('route ownership index', () => {
  it('keeps rail-first application ownership and longest settings scope with first-declaration ties', () => {
    const broad = immutable(manifest('broad', ['/shared'], 1, page('/settings/shared', [undefined, '/settings/shared/deep'])))
    const narrow = immutable(manifest('narrow', ['/shared/deep'], 2, page('/settings/shared/deep', [undefined, '/settings/shared/deep/extra'])))
    withManifests([narrow, broad], () => {
      expect(manifestForPath('/shared/deep/7?view=board#row')).toBe(broad)
      expect(manifestForPath('/sharedx')).toBeNull()
      expect(settingsPartForPath('/settings/shared/deep/7')?.part).toBe(broad.settings!.parts[1])
      expect(settingsPartForPath('/settings/shared/deep/extra/7')?.manifest).toBe(narrow)
      expect(settingsPartForPath('/settings/shared#deep')?.part).toBe(broad.settings!.parts[0])
    })
  })

  it('matches the scan across overlapping, empty, root, trailing and relative prefixes', () => {
    const list = [
      manifest('late', ['/a/b', '/z/'], 20, page('/settings/a', [undefined, '/settings/a/deep'])),
      manifest('first', ['/a', 'relative', '/double/'], 1, page('/settings/a', ['/elsewhere', '/settings/a/deep'])),
      manifest('root', ['/'], 30, page('/', [undefined, '//settings'])),
      manifest('empty', [''], 40, page('', [undefined, 'relative/settings'])),
    ].map(immutable)
    const paths = ['', '/', '//', '/a', '/a/b/c', '/ax', '/a//b', '/a/b/', '/z/', '/z//1', '/z/1', 'relative/x', 'relativex', '/double//x', '/settings/a', '/settings/a/deep/1', '/elsewhere/x', '//settings/x', 'relative/settings/1', '/missing']
    withManifests(list, () => {
      for (const path of paths.flatMap(path => [path, `${path}?q=x#part`, `${path}#part?q=x`])) {
        const expected = scanned(path)
        expect(manifestForPath(path), path).toBe(expected.owner)
        expect(settingsPartForPath(path), path).toEqual(expected.settings)
      }
    })
  })

  it('does not revisit immutable declarations for repeated distinct record paths', () => {
    let reads = 0
    const list = Array.from({ length: 200 }, (_, index) => {
      const item = manifest(`pilot${index}`, [`/pilot${index}`], index, page(`/settings/pilot${index}`, [undefined, `/settings/pilot${index}/advanced`]))
      const prefixes = item.routePrefixes
      const settings = item.settings!
      Object.defineProperty(item, 'routePrefixes', { get: () => { reads++; return prefixes } })
      Object.defineProperty(item, 'settings', { get: () => { reads++; return settings } })
      return immutable(item)
    })
    withManifests(list, () => {
      manifestForPath('/pilot199/1')
      settingsPartForPath('/settings/pilot199/advanced/1')
      reads = 0
      for (let index = 0; index < 50; index++) {
        expect(manifestForPath(`/pilot199/${index}?q=${index}`)?.id).toBe('pilot199')
        expect(settingsPartForPath(`/settings/pilot199/advanced/${index}`)?.part.id).toBe('part-1')
        expect(manifestForPath(`/unclaimed/${index}`)).toBeNull()
      }
      expect(reads).toBe(0)
    })
  })

  it('observes mutable test metadata immediately and reusing a fixture in another override', () => {
    const item = manifest('mutable', ['/before'], 10, page('/settings/before', [undefined, '/settings/before/extra']))
    withManifests([item], () => {
      expect(manifestForPath('/before/1')).toBe(item)
      expect(settingsPartForPath('/settings/before/extra/1')?.part.id).toBe('part-1')
      item.routePrefixes[0] = '/after'
      item.settings!.to = '/settings/after'
      item.settings!.parts[1]!.within = '/settings/after/extra'
      expect(manifestForPath('/before/1')).toBeNull()
      expect(manifestForPath('/after/1')).toBe(item)
      expect(settingsPartForPath('/settings/before/extra/1')).toBeNull()
      expect(settingsPartForPath('/settings/after/extra/1')?.part.id).toBe('part-1')
    })
    item.routePrefixes.push('/later')
    withManifests([item], () => expect(manifestForPath('/later')).toBe(item))
    expect(activeManifests()).toBe(appManifests)
  })

  it('does not let a caller mutate the cached settings ownership wrapper', () => {
    const item = immutable(manifest('pilot', ['/pilot'], 10, page('/settings/pilot', [undefined, '/settings/pilot/advanced'])))
    withManifests([item], () => {
      const owner = settingsPartForPath('/settings/pilot/advanced')!
      owner.part = item.settings!.parts[0]!
      expect(settingsPartForPath('/settings/pilot/advanced')?.part.id).toBe('part-1')
    })
  })

  it('restores static ownership after async completion and rejection', async () => {
    const original = manifestForPath('/hr')
    const item = immutable(manifest('temporary', ['/hr']))
    await withManifests([item], async () => {
      await Promise.resolve()
      expect(manifestForPath('/hr')).toBe(item)
    })
    expect(manifestForPath('/hr')).toBe(original)
    await expect(withManifests([item], async () => { throw new Error('failed') })).rejects.toThrow('failed')
    expect(manifestForPath('/hr')).toBe(original)
  })

  it('rechecks live capabilities and feature grants after the same indexed route is warm', () => {
    const item = manifest('pilot', ['/pilot'])
    item.routeCapabilities = [{ pattern: /^\/pilot(?:\/|$)/, capability: 'pilot.items.read' }]
    withManifests([immutable(item)], () => {
      const allowed = { capabilities: ['pilot.items.read'], platform: { readable_features: ['pilot.enabled'], writable_features: ['pilot.enabled'] } }
      expect(canReachPath(allowed, '/pilot/1')).toBe(true)
      expect(canReachPath({ ...allowed, capabilities: [] }, '/pilot/1')).toBe(false)
      expect(canReachPath({ ...allowed, platform: { readable_features: [], writable_features: [] } }, '/pilot/1')).toBe(false)
      allowed.capabilities.length = 0
      expect(canReachPath(allowed, '/pilot/1')).toBe(false)
    })
  })
})

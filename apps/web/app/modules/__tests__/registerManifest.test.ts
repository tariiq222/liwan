import { afterEach, describe, expect, it } from 'vitest'
import { activeManifests, allManifests, appManifests, manifestForPath, registerAppManifest, resetRegisteredManifestsForTests } from '../manifests'
import { featureForPath, MODULE_FEATURES } from '../registry'
import type { AppManifest } from '../types'

const layered: AppManifest = {
  id: 'layered',
  feature: 'layered.enabled',
  routePrefixes: ['/layered'],
  rail: [{ id: 'layered', labelKey: 'nav.layered', icon: 'i-lucide-handshake', to: '/layered', order: 900 }],
  nav: [],
  landing: [{ path: '/layered', capability: 'layered.read' }],
}

afterEach(() => {
  resetRegisteredManifestsForTests()
  delete MODULE_FEATURES.layered
})

describe('registerAppManifest', () => {
  it('adds a manifest to the manifests in force without touching the discovered list', () => {
    const discovered = appManifests.length
    registerAppManifest(layered)
    expect(appManifests).toHaveLength(discovered)
    expect(allManifests()).toHaveLength(discovered + 1)
    expect(activeManifests().map(manifest => manifest.id)).toContain('layered')
    expect(manifestForPath('/layered/anything')?.id).toBe('layered')
    expect(featureForPath('/layered')).toBe('layered.enabled')
  })

  it('derives the module feature of its rail entries', () => {
    expect(MODULE_FEATURES.layered).toBeUndefined()
    registerAppManifest(layered)
    expect(MODULE_FEATURES.layered).toBe('layered.enabled')
  })

  it('is idempotent for the same id, so a plugin that runs on every request registers once', () => {
    registerAppManifest(layered)
    registerAppManifest(layered)
    expect(activeManifests().filter(manifest => manifest.id === 'layered')).toHaveLength(1)
  })

  it('refuses an id or a rail id an application already declares', () => {
    const [first] = appManifests
    expect(() => registerAppManifest({ ...layered, id: first!.id })).toThrow(/already declared/)
    expect(() => registerAppManifest({ ...layered, rail: [{ ...layered.rail[0]!, id: first!.rail[0]!.id }] })).toThrow(/already declared/)
  })

  it('refuses a route prefix that is, contains or sits inside one an application or another layer claims', () => {
    for (const prefix of ['/projects', '/projects/layered', '/account']) {
      expect(() => registerAppManifest({ ...layered, routePrefixes: ['/layered', prefix] }), prefix).toThrow(/already declared/)
    }
    expect(activeManifests()).toHaveLength(appManifests.length)
    registerAppManifest(layered)
    expect(() => registerAppManifest({ ...layered, id: 'other', rail: [] })).toThrow(/already declared/)
  })

  it('finds no clash among the applications\' own route prefixes', () => {
    const claimed = appManifests.flatMap(manifest => manifest.routePrefixes)
    const clashes = claimed.filter((prefix, index) => claimed.some((other, at) => at !== index && (prefix === other || prefix.startsWith(`${other}/`))))
    expect(clashes).toEqual([])
  })

  it('keeps the rail order across discovered and registered manifests', () => {
    registerAppManifest(layered)
    const orders = activeManifests().map(manifest => Math.min(...manifest.rail.map(entry => entry.order)))
    expect(orders).toEqual([...orders].sort((a, b) => a - b))
  })
})

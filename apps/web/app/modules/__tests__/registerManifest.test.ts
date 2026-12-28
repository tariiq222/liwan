import { afterEach, describe, expect, it } from 'vitest'
import { activeManifests, allManifests, appManifests, manifestForPath, registerAppManifest, resetRegisteredManifestsForTests, settingsPartForPath } from '../manifests'
import { featureForPath, MODULE_FEATURES } from '../registry'
import type { AppManifest, AppSettingsPage } from '../types'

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

  it('owns its settings page once registered, keeps the applications\' own paths, and owns nothing after a reset', () => {
    const settings: AppSettingsPage = {
      id: 'layered', labelKey: 'nav.layered', icon: 'i-lucide-handshake', to: '/settings/layered',
      parts: [{ id: 'main', labelKey: 'nav.layered', icon: 'i-lucide-handshake', capability: 'layered.read' }],
    }
    const paths = appManifests.flatMap(manifest => manifest.routePrefixes)
    const owners = paths.map(path => manifestForPath(path)?.id)
    expect(settingsPartForPath('/settings/layered')?.manifest.id).not.toBe('layered')
    registerAppManifest({ ...layered, settings })
    expect(settingsPartForPath('/settings/layered/inner')?.manifest.id).toBe('layered')
    expect(paths.map(path => manifestForPath(path)?.id)).toEqual(owners)
    resetRegisteredManifestsForTests()
    expect(manifestForPath('/layered')).toBeNull()
    expect(settingsPartForPath('/settings/layered')?.manifest.id).not.toBe('layered')
  })

  it('returns one array instance until the next registration, so caches keyed by it hit', () => {
    registerAppManifest(layered)
    const first = activeManifests()
    expect(activeManifests()).toBe(first)
    registerAppManifest(layered)
    expect(allManifests()).toBe(first)
    registerAppManifest({ ...layered, id: 'second', routePrefixes: ['/second'], rail: [] })
    const second = activeManifests()
    expect(second).not.toBe(first)
    expect(activeManifests()).toBe(second)
    resetRegisteredManifestsForTests()
    expect(activeManifests()).toBe(appManifests)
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

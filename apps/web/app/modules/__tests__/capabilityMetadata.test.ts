import { describe, expect, it } from 'vitest'
import { activeManifests, appManifests, withManifests } from '../manifests'
import { canUse, capabilityAllowed, declaredSubFeatures, featureForCapability, isWriteCapability, subFeatureForCapability } from '../registry'
import type { AppManifest } from '../types'

function manifest(id: string, order: number): AppManifest {
  return {
    id, feature: `${id}.enabled`, routePrefixes: [`/${id}`],
    rail: [{ id, labelKey: id, icon: 'i-lucide-circle', to: `/${id}`, order }], nav: [],
    capabilityAliases: {}, readCapabilities: [], subFeatures: {},
  }
}

function immutable(item: AppManifest): AppManifest {
  Object.freeze(item.capabilityAliases)
  Object.freeze(item.readCapabilities)
  Object.freeze(item.subFeatures)
  return Object.freeze(item)
}

describe('capability declaration index', () => {
  it('keeps first truthy alias, read unions, last sub-feature declaration and longest arbitrary prefix', () => {
    const first = manifest('first', 1)
    const last = manifest('last', 2)
    first.capabilityAliases = { 'shared.open': 'first.enabled', 'empty.open': '' }
    last.capabilityAliases = { 'shared.open': 'last.enabled', 'empty.open': 'last.enabled' }
    first.readCapabilities = ['custom.execute']
    last.readCapabilities = ['another.execute']
    first.subFeatures = { '': 'fallback', pilot: 'broad', 'pilot.special': 'first.special', 'pilot.special.': 'narrow' }
    last.subFeatures = { 'pilot.special': 'last.special' }
    withManifests([immutable(last), immutable(first)], () => {
      expect(featureForCapability('shared.open')).toBe('first.enabled')
      expect(featureForCapability('empty.open')).toBe('last.enabled')
      expect(isWriteCapability('shared.open')).toBe(false)
      expect(isWriteCapability('custom.execute')).toBe(false)
      expect(isWriteCapability('another.execute')).toBe(false)
      expect(isWriteCapability('unknown.execute')).toBe(true)
      expect(subFeatureForCapability('pilot.special.read')).toBe('narrow')
      expect(subFeatureForCapability('pilot.specialize')).toBe('last.special')
      expect(subFeatureForCapability('pilot.read')).toBe('broad')
      expect(subFeatureForCapability('elsewhere.read')).toBe('fallback')
      expect(declaredSubFeatures()).toEqual({ '': 'fallback', pilot: 'broad', 'pilot.special': 'last.special', 'pilot.special.': 'narrow' })
    })
  })

  it.each([22, 100])('does not reread %i immutable declarations for distinct capabilities', (count) => {
    let reads = 0
    const list = Array.from({ length: count }, (_, index) => {
      const item = manifest(`pilot${index}`, index)
      item.capabilityAliases = { [`pilot${index}.open`]: `pilot${index}.enabled` }
      item.readCapabilities = [`pilot${index}.execute`]
      item.subFeatures = { [`pilot${index}.area.`]: `pilot${index}.area` }
      for (const key of ['capabilityAliases', 'readCapabilities', 'subFeatures'] as const) {
        const value = item[key]
        Object.freeze(value)
        Object.defineProperty(item, key, { get: () => { reads++; return value } })
      }
      return Object.freeze(item)
    })
    withManifests(list, () => {
      const id = `pilot${count - 1}`
      featureForCapability(`${id}.open`)
      isWriteCapability(`${id}.execute`)
      subFeatureForCapability(`${id}.area.read`)
      reads = 0
      for (let index = 0; index < 50; index++) {
        expect(featureForCapability(`${id}.open`)).toBe(`${id}.enabled`)
        expect(isWriteCapability(`${id}.execute`)).toBe(false)
        expect(subFeatureForCapability(`${id}.area.action${index}`)).toBe(`${id}.area`)
        expect(featureForCapability(`unknown${index}.read`)).toBe(`unknown${index}.enabled`)
        expect(subFeatureForCapability(`unknown${index}.read`)).toBeNull()
      }
      expect(reads).toBe(0)
    })
  })

  it('observes in-place mutation and replacement of mutable override declarations', () => {
    const item = manifest('mutable', 1)
    withManifests([item], () => {
      expect(featureForCapability('shared.open')).toBe('shared.enabled')
      expect(isWriteCapability('mutable.execute')).toBe(true)
      expect(subFeatureForCapability('mutable.area.read')).toBeNull()
      item.capabilityAliases!['shared.open'] = 'mutable.enabled'
      item.readCapabilities!.push('mutable.execute')
      item.subFeatures!['mutable.area.'] = 'mutable.area'
      expect(featureForCapability('shared.open')).toBe('mutable.enabled')
      expect(isWriteCapability('mutable.execute')).toBe(false)
      expect(subFeatureForCapability('mutable.area.read')).toBe('mutable.area')
      item.capabilityAliases = {}
      item.readCapabilities = []
      item.subFeatures = { 'mutable.': 'mutable.other' }
      expect(featureForCapability('shared.open')).toBe('shared.enabled')
      expect(isWriteCapability('mutable.execute')).toBe(true)
      expect(subFeatureForCapability('mutable.area.read')).toBe('mutable.other')
    })
    item.subFeatures = { 'mutable.area.': 'mutable.changed' }
    withManifests([item], () => expect(subFeatureForCapability('mutable.area.read')).toBe('mutable.changed'))
    expect(activeManifests()).toBe(appManifests)
  })

  it('does not index nested mutable metadata in an otherwise frozen manifest', () => {
    const item = Object.freeze(manifest('shallow', 1))
    withManifests([item], () => {
      expect(subFeatureForCapability('shallow.area.read')).toBeNull()
      item.subFeatures!['shallow.area.'] = 'shallow.area'
      item.capabilityAliases!['custom.open'] = 'shallow.enabled'
      item.readCapabilities!.push('custom.execute')
      expect(subFeatureForCapability('shallow.area.read')).toBe('shallow.area')
      expect(featureForCapability('custom.open')).toBe('shallow.enabled')
      expect(isWriteCapability('custom.execute')).toBe(false)
    })
  })

  it('returns detached maps and always reads an explicitly supplied mutable map', () => {
    const item = manifest('pilot', 1)
    item.subFeatures = { 'pilot.area.': 'pilot.area' }
    withManifests([immutable(item)], () => {
      const copy = declaredSubFeatures()
      copy['pilot.area.'] = 'tampered'
      copy['pilot.'] = 'extra'
      expect(declaredSubFeatures()).toEqual({ 'pilot.area.': 'pilot.area' })
      expect(subFeatureForCapability('pilot.area.read')).toBe('pilot.area')
      const supplied = { 'pilot.area.': 'custom' }
      expect(subFeatureForCapability('pilot.area.read', supplied)).toBe('custom')
      supplied['pilot.area.'] = 'changed'
      expect(subFeatureForCapability('pilot.area.read', supplied)).toBe('changed')
      expect(subFeatureForCapability('pilot.area.read', {})).toBeNull()
      expect(capabilityAllowed({ entitlements: { 'pilot.enabled': true } }, 'pilot.area.read', false, {})).toBe(true)
      expect(capabilityAllowed({ entitlements: { 'pilot.enabled': true } }, 'pilot.area.read', false)).toBe(false)
    })
  })

  it('rechecks live identity grants and read-only policy after metadata is warm', () => {
    const item = manifest('pilot', 1)
    item.subFeatures = { 'pilot.area.': 'pilot.area' }
    withManifests([immutable(item)], () => {
      const identity = { platform: { readable_features: ['pilot.enabled', 'pilot.area'], writable_features: ['pilot.enabled', 'pilot.area'] } }
      expect(canUse(identity, 'pilot.area.manage')).toBe(true)
      identity.platform.writable_features.pop()
      expect(canUse(identity, 'pilot.area.manage')).toBe(false)
      expect(canUse(identity, 'pilot.area.read')).toBe(true)
      identity.platform.readable_features.pop()
      expect(canUse(identity, 'pilot.area.read')).toBe(false)
      expect(canUse({ capabilities: [] }, 'pilot.area.manage')).toBe(true)
      expect(canUse({ platform: { ...identity.platform, read_only: true } }, 'documents.items.manage')).toBe(false)
    })
  })

  it('restores production metadata after asynchronous override completion or rejection', async () => {
    const original = featureForCapability('liwan.internal')
    const item = manifest('temporary', 1)
    item.capabilityAliases = { 'liwan.internal': 'temporary.enabled' }
    await withManifests([immutable(item)], async () => {
      await Promise.resolve()
      expect(featureForCapability('liwan.internal')).toBe('temporary.enabled')
    })
    expect(featureForCapability('liwan.internal')).toBe(original)
    await expect(withManifests([item], async () => { throw new Error('failed') })).rejects.toThrow('failed')
    expect(featureForCapability('liwan.internal')).toBe(original)
  })
})

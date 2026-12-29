import { describe, expect, it } from 'vitest'
import { canReach, canReachPath, isPersonalPath } from '../accessPolicy'
import { withManifests } from '../../modules/manifests'
import type { AppManifest } from '../../modules/types'

const fixture = (id: string): AppManifest => ({
  id, feature: `${id}.enabled`, routePrefixes: [`/${id}`, `/personal/${id}`], rail: [], nav: [],
  personal: [{ id, labelKey: id, descriptionKey: id, section: 'profile', icon: 'i-lucide-user', to: `/personal/${id}`, capability: `${id}.items.read`, servedFromHomeCompany: true }],
  routeCapabilities: [{ pattern: new RegExp(`^/personal/${id}(?:/|$)`), capability: `${id}.items.read` }],
})

function freezePersonal(manifest: AppManifest): AppManifest {
  manifest.personal!.forEach(Object.freeze)
  Object.freeze(manifest.personal)
  return Object.freeze(manifest)
}

describe('personal path metadata index', () => {
  it.each([22, 100])('does not re-read %i immutable personal declarations on repeated lookups', count => {
    let reads = 0
    const manifests = Array.from({ length: count }, (_, i) => {
      const manifest = fixture(`indexed-${i}`)
      Object.defineProperty(manifest.personal![0], 'to', { get: () => { reads++; return `/personal/indexed-${i}` }, enumerable: true })
      return freezePersonal(manifest)
    })
    withManifests(manifests, () => {
      expect(isPersonalPath('/projects')).toBe(false)
      reads = 0
      for (let i = 0; i < 50; i++) {
        expect(isPersonalPath('/projects')).toBe(false)
        expect(isPersonalPath('/personal/indexed-0/42?tab=a#b')).toBe(true)
        expect(isPersonalPath('/personal/indexed-0-other')).toBe(false)
      }
      expect(reads).toBe(0)
    })
  })

  it('observes nested mutable entries and array additions inside frozen manifests', () => {
    const manifest = fixture('mutable')
    Object.freeze(manifest)
    withManifests([manifest], () => {
      expect(isPersonalPath('/personal/mutable')).toBe(true)
      manifest.personal![0]!.servedFromHomeCompany = undefined
      expect(isPersonalPath('/personal/mutable')).toBe(false)
      manifest.personal![0]!.servedFromHomeCompany = true
      manifest.personal![0]!.to = '/moved'
      expect(isPersonalPath('/personal/mutable')).toBe(false)
      expect(isPersonalPath('/moved/1')).toBe(true)
      manifest.personal!.push({ ...manifest.personal![0]!, to: '/added' })
      expect(isPersonalPath('/added')).toBe(true)
    })
    withManifests([freezePersonal(fixture('other'))], () => expect(isPersonalPath('/moved')).toBe(false))
    expect(isPersonalPath('/moved')).toBe(false)
  })

  it('keeps home and working capabilities live while identities and feature grants switch', async () => {
    const manifest = freezePersonal(fixture('pilot'))
    await withManifests([manifest], async () => {
      const identity = { capabilities: [], home_capabilities: ['pilot.items.read'], platform: { readable_features: ['pilot.enabled'], writable_features: ['pilot.enabled'] } }
      expect(canReach(identity, 'pilot.items.read', '/personal/pilot')).toBe(true)
      expect(canReach({ ...identity, home_capabilities: [] }, 'pilot.items.read', '/personal/pilot')).toBe(false)
      expect(canReach({ ...identity, platform: { readable_features: [], writable_features: [] } }, 'pilot.items.read', '/personal/pilot')).toBe(false)
      await Promise.resolve()
      expect(canReachPath(identity, '/personal/pilot')).toBe(true)
      identity.home_capabilities = []
      expect(canReachPath(identity, '/personal/pilot')).toBe(false)
      expect(canReach(identity, 'pilot.items.read', '/pilot')).toBe(false)
    })
  })
})

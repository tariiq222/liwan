import { describe, expect, it } from 'vitest'
import { allNavItems, contextLinksForModule, featureForRailModule, moduleContextLinks, shellModuleList, sidebarMenuForModule, useNav, visibleSettingsPages, visibleShellModules } from '../shellModules'
import { withManifests } from '../../../modules/manifests'
import type { AppManifest } from '../../../modules/types'

function freezeMetadata<T>(value: T): T {
  if (value && typeof value === 'object') {
    for (const child of Object.values(value)) freezeMetadata(child)
    Object.freeze(value)
  }
  return value
}

function manifest(id: string, order = 1): AppManifest {
  return {
    id, feature: `${id}.enabled`, routePrefixes: [`/${id}`],
    rail: [{ id, order, labelKey: `nav.${id}`, icon: 'i-lucide-house', to: `/${id}` }],
    nav: [{ to: `/${id}`, labelKey: `nav.${id}`, icon: 'i-lucide-house', shortcut: '', capability: 'liwan.internal' }],
    contextLinks: path => [{ id, to: path ?? `/${id}`, labelKey: `nav.${id}`, icon: 'i-lucide-house', capability: 'liwan.internal' }],
  }
}

const identity = { capabilities: [] as string[] }

describe('shell navigation metadata indexes', () => {
  it.each([22, 100])('does not revisit static rail declarations for %i modules after warming', (count) => {
    let railReads = 0
    const manifests = Array.from({ length: count }, (_, index) => {
      const entry = manifest(`app${index}`, index)
      const rail = freezeMetadata(entry.rail)
      Object.defineProperty(entry, 'rail', { get: () => { railReads++; return rail } })
      return freezeMetadata(entry)
    })
    withManifests(manifests, () => {
      const expected = visibleShellModules(identity)
      allNavItems()
      shellModuleList()
      railReads = 0
      for (const entry of manifests) {
        expect(featureForRailModule(entry.id)).toBe(entry.feature)
        expect(moduleContextLinks(entry.id, '/live')[0]?.to).toBe('/live')
        expect(sidebarMenuForModule(entry.id)).toBeUndefined()
      }
      expect(visibleShellModules(identity)).toEqual(expected)
      expect(railReads).toBe(0)
      expect(expected.map(module => module.id)).toEqual(['home', ...manifests.map(entry => entry.id)])
    })
  })

  it('returns detached nav and rail data without poisoning static declarations', () => {
    const entry = freezeMetadata({
      ...manifest('pilot'), nav: [{ ...manifest('pilot').nav[0]!, anyCapabilities: ['pilot.read'] }],
      settings: { id: 'pilot', labelKey: 'settings.pilot', icon: 'i-lucide-house' as const, to: '/settings/apps/pilot', parts: [{ id: 'extra', labelKey: 'settings.extra', icon: 'i-lucide-house' as const, capability: 'pilot.read', capabilityPaths: { 'pilot.read': '/pilot' } }] },
    })
    withManifests([entry], () => {
      const nav = allNavItems()
      const pilot = nav.find(item => item.module === 'pilot')!
      pilot.to = '/tampered'
      pilot.anyCapabilities!.push('tampered')
      const settings = nav.find(item => item.to === '/settings/apps/pilot#extra')!
      Object.assign(settings.capabilityPaths!, { 'pilot.read': '/tampered' })
      nav[0]!.to = '/tampered-home'
      const modules = shellModuleList()
      modules.find(module => module.id === 'pilot')!.to = '/tampered'
      expect(allNavItems().find(item => item.module === 'pilot')).toMatchObject({ to: '/pilot', anyCapabilities: ['pilot.read'] })
      expect(allNavItems()[0]!.to).toBe('/')
      expect(allNavItems().find(item => item.to === '/settings/apps/pilot#extra')?.capabilityPaths).toEqual({ 'pilot.read': '/pilot' })
      expect(shellModuleList().find(module => module.id === 'pilot')!.to).toBe('/pilot')
    })
  })

  it('keeps mutable manifest edits live in the same override and restores after it', () => {
    const entry = manifest('mutable')
    withManifests([entry], () => {
      expect(featureForRailModule('mutable')).toBe('mutable.enabled')
      expect(allNavItems().some(item => item.to === '/mutable')).toBe(true)
      entry.feature = 'replacement.enabled'
      entry.rail[0]!.id = 'replacement'
      entry.rail[0]!.to = '/replacement'
      entry.nav[0]!.module = 'replacement'
      entry.nav[0]!.to = '/replacement'
      expect(featureForRailModule('mutable')).toBeUndefined()
      expect(featureForRailModule('replacement')).toBe('replacement.enabled')
      expect(visibleShellModules(identity).find(module => module.id === 'replacement')!.to).toBe('/replacement')
      entry.settings = { id: 'mutable', labelKey: 'settings.mutable', icon: 'i-lucide-house', to: '/settings/apps/mutable', parts: [{ id: 'live', labelKey: 'settings.live', icon: 'i-lucide-house', capability: 'mutable.read' }] }
      expect(allNavItems().some(item => item.to === '/settings/apps/mutable#live')).toBe(true)
      entry.settings.parts[0]!.id = 'changed'
      expect(allNavItems().some(item => item.to === '/settings/apps/mutable#changed')).toBe(true)
      entry.nav.push({ ...entry.nav[0]!, to: '/replacement/next' })
      expect(allNavItems().filter(item => item.module === 'replacement').map(item => item.to)).toEqual(['/replacement', '/replacement/next'])
    })
    expect(featureForRailModule('replacement')).toBeUndefined()
  })

  it('keeps nested edits live when only the manifest object is frozen', () => {
    const entry = Object.freeze(manifest('shallow'))
    withManifests([entry], () => {
      expect(allNavItems().some(item => item.to === '/shallow')).toBe(true)
      entry.nav[0]!.to = '/shallow/next'
      entry.rail[0]!.to = '/shallow/next'
      expect(visibleShellModules(identity).find(module => module.id === 'shallow')!.to).toBe('/shallow/next')
      entry.rail[0]!.id = ''
      entry.nav[0]!.module = ''
      expect(featureForRailModule('')).toBeUndefined()
      expect(useNav(identity).some(item => item.to === '/shallow/next')).toBe(false)
    })
  })

  it('preserves duplicate rails, first owner, module overrides and first reachable fallback', () => {
    const first = manifest('first', 2)
    const second = manifest('second', 1)
    first.rail = [{ ...first.rail[0]!, id: 'shared', to: '/first/missing' }, { ...first.rail[0]!, id: 'shared', to: '/first/exact' }]
    first.nav = [{ ...first.nav[0]!, module: 'shared', to: '/first/fallback' }, { ...first.nav[0]!, module: 'shared', to: '/first/exact' }, { ...first.nav[0]!, module: 'unknown', to: '/first/unknown' }]
    second.rail = [{ ...second.rail[0]!, id: 'shared' }]
    second.nav = []
    second.sidebar = { rows: [] }
    withManifests(freezeMetadata([first, second]), () => {
      expect(featureForRailModule('shared')).toBe('second.enabled')
      expect(moduleContextLinks('shared')[0]?.id).toBe('second')
      expect(sidebarMenuForModule('shared')).toBe(second.sidebar)
      expect(featureForRailModule('home')).toBeNull()
      expect(featureForRailModule('unknown')).toBeUndefined()
      expect(visibleShellModules(identity).filter(module => module.id === 'shared').map(module => module.to)).toEqual(['/first/fallback', '/first/fallback', '/first/exact'])
      expect(useNav(identity).some(item => item.to === '/first/unknown')).toBe(false)
      expect(allNavItems().filter(item => item.module === 'shared').map(item => item.group)).toEqual(['first', 'first'])
    })
  })

  it('evaluates grants, commercial mode, root status and section settings after warming', () => {
    const entry = manifest('pilot')
    entry.settings = { id: 'pilot', labelKey: 'settings.pilot', icon: 'i-lucide-house', to: '/settings/apps/pilot', parts: [{ id: 'extra', labelKey: 'settings.extra', icon: 'i-lucide-house', capability: 'pilot.read', section: 'pilot.extra' }] }
    withManifests([freezeMetadata(entry)], () => {
      const actor = { capabilities: ['pilot.read', 'settings.subscription.manage', 'settings.company.manage'], customerCommercialEnabled: true, commercial: { mode: 'saas' as 'saas' | 'non_saas' }, is_root_company: true, sections: { 'pilot.extra': true }, platform: { readable_features: ['pilot.enabled'], writable_features: ['pilot.enabled'] } }
      expect(visibleSettingsPages(actor).some(({ page }) => page.id === 'pilot')).toBe(true)
      expect(useNav(actor).some(item => item.to === '/subscription')).toBe(true)
      expect(useNav(actor).some(item => item.to === '/setup')).toBe(true)
      actor.sections['pilot.extra'] = false
      actor.customerCommercialEnabled = false
      actor.commercial.mode = 'non_saas'
      actor.is_root_company = false
      actor.platform.readable_features.length = 0
      expect(visibleSettingsPages(actor).some(({ page }) => page.id === 'pilot')).toBe(false)
      expect(visibleShellModules(actor).some(module => module.id === 'pilot')).toBe(false)
      expect(useNav(actor).some(item => item.to === '/subscription' || item.to === '/setup')).toBe(false)
      actor.capabilities = []
      expect(contextLinksForModule('settings', actor)).toEqual([])
      expect(useNav(actor).map(item => item.to)).toEqual(['/'])
    })
  })
})

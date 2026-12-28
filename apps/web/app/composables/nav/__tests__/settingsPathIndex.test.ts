import { describe, expect, it } from 'vitest'
import { settingsPageForPath, settingsPageOpeningPath, settingsPages } from '../settingsSections'
import { withManifests } from '../../../modules/manifests'
import type { AppManifest } from '../../../modules/types'

const fixture = (id: string, order = 0): AppManifest => ({
  id, feature: `${id}.enabled`, routePrefixes: [`/${id}`], nav: [],
  rail: [{ id, labelKey: id, icon: 'i-lucide-settings', to: `/${id}`, order }],
  settings: { id, labelKey: id, icon: 'i-lucide-settings', to: `/settings/apps/${id}`, parts: [
    { id: 'main', labelKey: id, icon: 'i-lucide-settings', capability: `${id}.settings.manage` },
  ] },
})

function freezeSettings(manifest: AppManifest): AppManifest {
  manifest.settings!.parts.forEach(Object.freeze)
  Object.freeze(manifest.settings!.parts)
  Object.freeze(manifest.settings)
  Object.freeze(manifest.routePrefixes)
  return Object.freeze(manifest)
}

describe('settings path metadata index', () => {
  it.each([22, 100])('does not re-read %i immutable applications for ordinary navigation paths', count => {
    let reads = 0
    const manifests = Array.from({ length: count }, (_, i) => {
      const manifest = fixture(`indexed-${i}`, i)
      Object.defineProperty(manifest.settings!.parts[0], 'within', { get: () => { reads++; return `/outside/${i}` }, enumerable: true })
      return freezeSettings(manifest)
    })
    withManifests(manifests, () => {
      expect(settingsPageForPath('/projects')).toBeNull()
      reads = 0
      for (let i = 0; i < 50; i++) {
        expect(settingsPageForPath(`/projects/${i}`)).toBeNull()
        expect(settingsPageOpeningPath(`/projects/${i}`)).toBeNull()
      }
      expect(reads).toBe(0)
    })
  })

  it('preserves longest boundaries, moved parts, first ties and detached page copies', () => {
    const first = fixture('first', 0)
    first.settings!.parts.push({ ...first.settings!.parts[0]!, id: 'moved', within: '/settings/integrations/moved', to: '/elsewhere' })
    const second = fixture('second', 1)
    second.settings!.to = '/settings/integrations/moved'
    withManifests([freezeSettings(second), freezeSettings(first)], () => {
      expect(settingsPageForPath('/settings/integrations/moved/3?tab=x#part')?.id).toBe('first')
      expect(settingsPageForPath('/elsewhere/3')?.id).toBe('first')
      expect(settingsPageOpeningPath('/settings/integrations/moved')).toBeNull()
      expect(settingsPageOpeningPath('/settings/apps/first')?.id).toBe('first')
      expect(settingsPageOpeningPath('/settings/apps/first/3')).toBeNull()
      expect(settingsPageForPath('/elsewhere-other')).toBeNull()
      expect(settingsPageForPath('/settings/integrations/moved-other')?.id).toBe('integrations')
      const page = settingsPageForPath('/settings/apps/first')!
      page.to = '/changed-copy'
      expect(settingsPageForPath('/settings/apps/first')?.to).toBe('/settings/apps/first')
      expect(settingsPageForPath('/settings/apps/first')).not.toBe(page)
      expect(settingsPageForPath('/settings/apps/first')?.parts).toBe(first.settings!.parts)
    })
  })

  it('reads nested mutable fixtures live even when their parent objects are frozen', () => {
    const manifest = fixture('mutable')
    Object.freeze(manifest)
    Object.freeze(manifest.settings)
    withManifests([manifest], () => {
      expect(settingsPageForPath('/old')).toBeNull()
      manifest.settings!.parts[0]!.within = '/old'
      expect(settingsPageForPath('/old/1')?.id).toBe('mutable')
      manifest.settings!.parts[0]!.within = '/new'
      expect(settingsPageForPath('/old/1')).toBeNull()
      expect(settingsPageForPath('/new#part')?.id).toBe('mutable')
      manifest.settings!.parts.push({ ...manifest.settings!.parts[0]!, within: '/added' })
      expect(settingsPageForPath('/added')?.id).toBe('mutable')
    })
    withManifests([freezeSettings(fixture('different'))], () => expect(settingsPageForPath('/new')).toBeNull())
    expect(settingsPageForPath('/new')).toBeNull()
  })

  it('keeps returned foundation metadata live', () => {
    const company = settingsPages()[0]!
    const original = company.parts[0]!.within
    try {
      company.parts[0]!.within = '/temporary-company-part'
      expect(settingsPageForPath('/temporary-company-part')?.id).toBe('company')
    } finally {
      company.parts[0]!.within = original
    }
  })
})

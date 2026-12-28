import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { createI18n } from 'vue-i18n'
import { PLATFORM_CAPABILITIES } from '@liwan/commercial-contracts/platform'
import { SHELL_RESERVED_KEYS } from '@liwan/ui/app/composables/shortcuts/keymap'
import { activeManifests, appManifests, manifestForPath, registerAppManifest, resetRegisteredManifestsForTests } from '~/modules/manifests'
import { featureForCapability, featureForPath, MODULE_FEATURES } from '~/modules/registry'
import { canReach, canReachPath, firstAllowedPath, requiredCapabilityForPath } from '~/utils/accessPolicy'
import { allNavItems, contextLinksForModule, useNav } from '~/composables/nav/shellModules'
import { goKeyProblems } from '~/composables/nav/paletteModel'
import manifest from '../app/modules/platform-center/manifest'

const ALL = ['health.read', 'workspaces.read', 'backups.read', 'releases.read', 'audit.read'].map(name => `platform_center.${name}`)
const identity = (capabilities: string[], features = ['platform_center.enabled']) => ({ capabilities, platform: { readable_features: features, writable_features: features } })

beforeEach(() => { registerAppManifest(manifest) })
afterEach(() => { resetRegisteredManifestsForTests(); delete MODULE_FEATURES['platform-center'] })

describe('the platform centre manifest, registered', () => {
  it('is new to the customer build: unique id and rail id, an order no application uses, and no discovered manifest claims its prefix', () => {
    expect(appManifests.map(item => item.id)).not.toContain('platform-center')
    const all = activeManifests()
    expect(new Set(all.map(item => item.id)).size).toBe(all.length)
    const rail = all.flatMap(item => item.rail)
    expect(new Set(rail.map(entry => entry.id)).size).toBe(rail.length)
    expect(appManifests.flatMap(item => item.rail).map(entry => entry.order)).not.toContain(manifest.rail[0]!.order)
    expect(appManifests.flatMap(item => item.routePrefixes).some(prefix => prefix === '/platform-center' || '/platform-center'.startsWith(`${prefix}/`))).toBe(false)
  })

  it('keeps go keys and one-key jumps free: it declares none', () => {
    expect(goKeyProblems(allNavItems())).toEqual([])
    expect(manifest.nav.every(item => item.shortcut === '' && item.goKey === undefined)).toBe(true)
    for (const item of allNavItems()) expect(SHELL_RESERVED_KEYS).not.toContain(item.shortcut)
  })

  it('owns every nav, landing and context path and gates each by its own capability', () => {
    const own = (path: string) => manifestForPath(path)?.id
    for (const item of manifest.nav) {
      expect(own(item.to), item.to).toBe('platform-center')
      expect(requiredCapabilityForPath(item.to), item.to).toBe(item.capability)
    }
    for (const entry of manifest.landing ?? []) expect(requiredCapabilityForPath(entry.path), entry.path).toBe(entry.capability)
    for (const link of manifest.contextLinks!(undefined)) expect(requiredCapabilityForPath(link.to), link.to).toBe(link.capability)
    expect(requiredCapabilityForPath('/platform-center/workspaces/some-id')).toBe('platform_center.workspaces.read')
    expect(requiredCapabilityForPath('/platform-center/operations/some-id')).toBe('platform_center.workspaces.read')
  })

  it('derives its feature from its capabilities and its rail module', () => {
    expect(MODULE_FEATURES['platform-center']).toBe('platform_center.enabled')
    expect(featureForCapability('platform_center.audit.read')).toBe('platform_center.enabled')
    expect(featureForPath('/platform-center/backups')).toBe('platform_center.enabled')
  })

  it('opens a page only with the capability and the feature', () => {
    expect(canReach(identity(ALL), 'platform_center.health.read', '/platform-center')).toBe(true)
    expect(canReach(identity(ALL, ['hr.enabled']), 'platform_center.health.read', '/platform-center')).toBe(false)
    expect(canReach(identity(['platform_center.audit.read']), 'platform_center.health.read', '/platform-center')).toBe(false)
    expect(canReachPath(identity(['platform_center.audit.read']), '/platform-center/audit')).toBe(true)
    expect(canReachPath(identity(['platform_center.audit.read']), '/platform-center/backups')).toBe(false)
  })

  it('opens the index with the health or the workspaces capability, in the route gate and in the navigation', () => {
    for (const name of ['health.read', 'workspaces.read']) {
      const user = identity([`platform_center.${name}`])
      expect(canReachPath(user, '/platform-center'), name).toBe(true)
      expect(useNav(user).map(item => item.to), name).toContain('/platform-center')
      expect(contextLinksForModule('platform-center', user).map(link => link.to), name).toContain('/platform-center')
      expect(firstAllowedPath(user), name).toBe('/platform-center')
    }
    const other = identity(['platform_center.backups.read'])
    expect(canReachPath(other, '/platform-center')).toBe(false)
    expect(useNav(other).map(item => item.to)).not.toContain('/platform-center')
    expect(contextLinksForModule('platform-center', other).map(link => link.to)).toEqual(['/platform-center/backups'])
  })

  it('does not open the other pages with the health capability', () => {
    const user = identity(['platform_center.health.read'])
    for (const path of ['/platform-center/workspaces', '/platform-center/operations', '/platform-center/audit']) expect(canReachPath(user, path), path).toBe(false)
  })

  it('requires both workspace and customer access for customer files and navigation', () => {
    const path = '/platform-center/customers'
    const access = ['platform_center.workspaces.read', 'customers.read']
    const features = ['platform_center.enabled', 'customers.enabled']
    const granted = identity(access, features)
    expect(canReachPath(granted, path)).toBe(true)
    expect(canReachPath(granted, `${path}/23`)).toBe(true)
    expect(contextLinksForModule('platform-center', granted).map(link => link.to)).toContain(path)
    for (const user of [identity(access), identity(access, ['customers.enabled']), ...access.map(key => identity([key], features))]) {
      expect(canReachPath(user, path)).toBe(false)
      expect(canReachPath(user, `${path}/23`)).toBe(false)
      expect(useNav(user).map(item => item.to)).not.toContain(path)
      expect(contextLinksForModule('platform-center', user).map(link => link.to)).not.toContain(path)
    }
  })

  it('lands on the first page the user may open', () => {
    expect(firstAllowedPath(identity(['platform_center.backups.read', 'platform_center.audit.read']))).toBe('/platform-center/backups')
  })
})

describe('locale files', () => {
  const dir = join(__dirname, '..', 'i18n', 'locales')
  const read = (code: string, name: string) => JSON.parse(readFileSync(join(dir, code, `${name}.json`), 'utf8')) as Record<string, unknown>
  const FILES = ['platformCenter', 'platformCenterWorkspaces', 'platformCenterOperations', 'platformCenterBackups', 'platformCenterHealth', 'platformCenterReleases', 'platformCenterAudit', 'platformCenterCustomers', 'platformCenterModules', 'platformCenterJourney']
  const paths = (value: unknown, prefix = ''): string[] => value && typeof value === 'object'
    ? Object.entries(value).flatMap(([key, item]) => paths(item, prefix ? `${prefix}.${key}` : key)) : [prefix]

  it.each(FILES)('%s has the same keys in ar and en and its own top-level key', (name) => {
    const ar = read('ar', name)
    const en = read('en', name)
    expect(Object.keys(ar)).toEqual([name])
    expect(Object.keys(en)).toEqual([name])
    expect(paths(ar).sort()).toEqual(paths(en).sort())
  })

  it('words every nav label and the manifest title in both languages', () => {
    for (const code of ['ar', 'en']) {
      const keys = new Set(paths(read(code, 'platformCenter')))
      for (const key of [manifest.rail[0]!.labelKey, ...manifest.nav.map(item => item.labelKey)]) expect(keys, `${code} ${key}`).toContain(key)
    }
  })

  it.each(['ar', 'en'])('resolves a label for every platform capability in %s', (code) => {
    const i18n = createI18n({ legacy: false, locale: code, messages: { [code]: read(code, 'platformCenter') as Record<string, string> } })
    for (const name of PLATFORM_CAPABILITIES) {
      const key = `platformCenter.capabilities.${name}`
      expect(i18n.global.te(key), key).toBe(true)
      expect(i18n.global.t(key), key).not.toBe(key)
    }
  })

  it('is listed by the layer\'s nuxt.config, ar and en alike', async () => {
    const config = (await import('../nuxt.config')).default as { i18n: { locales: Array<{ code: string; files: string[] }> } }
    expect(config.i18n.locales.map(locale => locale.code)).toEqual(['ar', 'en'])
    for (const locale of config.i18n.locales) expect(locale.files).toEqual(FILES.map(name => `${locale.code}/${name}.json`))
  })
})

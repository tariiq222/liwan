import { describe, expect, it } from 'vitest'
import manifest from '../manifest'
import { appManifests, manifestForPath } from '../../manifests'
import { featureForCapability, featureForPath, MODULE_FEATURES } from '../../registry'
import { canReachPath, firstAllowedPath } from '../../../utils/accessPolicy'
import { visibleSettingsPages, visibleShellModules } from '../../../composables/nav/shellModules'
import { settingsDomainForPage } from '../../../composables/nav/settingsSections'

const READ = 'healthcare.patients.read'
const tenant = (capabilities: string[], features: string[] = ['healthcare.enabled']) => ({
  role: 'user', capabilities, platform: { readable_features: features, writable_features: features },
})
const railIds = (identity: ReturnType<typeof tenant>) => visibleShellModules(identity).map(item => item.id)

describe('healthcare manifest', () => {
  it('is discovered and owns /healthcare behind healthcare.enabled', () => {
    expect(appManifests.map(item => item.id)).toContain('healthcare')
    expect(manifestForPath('/healthcare')?.id).toBe('healthcare')
    expect(manifest.feature).toBe('healthcare.enabled')
    expect(MODULE_FEATURES.healthcare).toBe('healthcare.enabled')
    expect(featureForPath('/healthcare')).toBe('healthcare.enabled')
    expect(featureForCapability(READ)).toBe('healthcare.enabled')
  })

  it('opens the landing page and the rail entry to a patient reader only', () => {
    expect(canReachPath(tenant([READ]), '/healthcare')).toBe(true)
    expect(firstAllowedPath(tenant([READ]))).toBe('/healthcare')
    expect(railIds(tenant([READ]))).toContain('healthcare')
    for (const capabilities of [[], ['healthcare.settings.manage'], ['healthcare.audit.read'], ['access.users.read', 'hr.employees.read']]) {
      expect(canReachPath(tenant(capabilities), '/healthcare'), capabilities.join()).toBe(false)
      expect(railIds(tenant(capabilities)), capabilities.join()).not.toContain('healthcare')
    }
  })

  it('opens its settings page to any healthcare capability, and the branch switches to the settings manager', () => {
    const SETTINGS = '/settings/apps/healthcare'
    for (const capability of [READ, 'healthcare.records.read', 'healthcare.audit.read', 'healthcare.settings.manage']) {
      expect(canReachPath(tenant([capability]), SETTINGS), capability).toBe(true)
    }
    expect(canReachPath(tenant(['hr.employees.read', 'access.users.read']), SETTINGS)).toBe(false)
    expect(canReachPath(tenant([READ], ['hr.enabled']), SETTINGS)).toBe(false)
    const parts = (capabilities: string[]) => visibleSettingsPages(tenant(capabilities)).find(({ page }) => page.id === 'healthcare')!.parts.map(part => part.id)
    const cards = ['patient-file', 'confidentiality', 'encounters', 'practitioners', 'prescriptions']
    expect(parts([READ])).toEqual(cards)
    expect(parts(['healthcare.settings.manage'])).toEqual([...cards, 'branch-access'])
    expect(settingsDomainForPage('healthcare')?.id).toBe('healthcare')
  })

  it('closes the rail entry and the route without the feature', () => {
    const closed = tenant([READ], ['hr.enabled'])
    expect(canReachPath(closed, '/healthcare')).toBe(false)
    expect(railIds(closed)).not.toContain('healthcare')
  })
})

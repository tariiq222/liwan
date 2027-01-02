import { describe, expect, it } from 'vitest'
import { canReach, canReachPath, canView, planDenialCode } from '../../../utils/accessPolicy'
import { visibleSettingsPages } from '../../../composables/nav/shellModules'
import manifest from '../manifest'

const CAPABILITIES = ['telephony.use', 'telephony.manage', 'telephony.supervise']
const FEATURES = ['telephony.enabled', 'telephony.queues', 'telephony.ivr']
const identity = (writable: string[], is_demo = false) => ({
  capabilities: CAPABILITIES,
  platform: { readable_features: FEATURES, writable_features: writable, is_demo },
})
const READ_PAGES = ['/calls', '/calls/5', '/calls/routing', '/calls/reports', '/calls/agents']
const SETTINGS_PAGES = ['/settings/apps/telephony', '/settings/apps/telephony/ivr']
const PAGES = [...READ_PAGES, ...SETTINGS_PAGES]
const WRITE_PAGES = [
  '/calls/report-schedules/new', '/calls/report-schedules/3/edit',
  '/settings/apps/telephony/lines/new', '/settings/apps/telephony/lines/3/edit',
  '/settings/apps/telephony/queues/new', '/settings/apps/telephony/queues/3/edit',
]

describe.each([false, true])('a tenant that can only read telephony (demo %s)', (is_demo) => {
  const reader = identity([], is_demo)

  it('opens the safe list and record pages', () => {
    for (const path of READ_PAGES) {
      expect(canReachPath(reader, path), path).toBe(true)
      expect(planDenialCode(reader, path), path).toBeNull()
    }
  })

  it('keeps ordinary read-only settings and refuses them for a demo', () => {
    for (const path of SETTINGS_PAGES) {
      expect(canReachPath(reader, path), path).toBe(!is_demo)
      expect(planDenialCode(reader, path), path).toBeNull()
    }
    expect(visibleSettingsPages(reader).some(({ page }) => page.id === 'telephony')).toBe(!is_demo)
  })

  it('closes every new and edit page', () => {
    for (const path of WRITE_PAGES) {
      expect(canReachPath(reader, path), path).toBe(false)
      expect(planDenialCode(reader, path), path).toBe('feature_not_included')
    }
  })

  it('shows what each capability covers and offers no change, the call chip included', () => {
    for (const capability of CAPABILITIES) {
      expect(canView(reader, capability), capability).toBe(true)
      expect(canReach(reader, capability), capability).toBe(false)
    }
  })
})

describe('a tenant that can write telephony', () => {
  it('opens every page and keeps the controls', () => {
    const writer = identity(FEATURES)
    for (const path of [...PAGES, ...WRITE_PAGES]) expect(canReachPath(writer, path), path).toBe(true)
    for (const capability of CAPABILITIES) expect(canReach(writer, capability), capability).toBe(true)
  })

  it('groups telephony settings into telephony and settings tabs while keeping all part IDs intact', () => {
    expect(manifest.settings?.parts.map(part => part.id)).toEqual([
      'lines', 'extensions', 'businessHours', 'ivr', 'recording', 'queues', 'queueSettings', 'breakReasons',
    ])
    expect(manifest.settings?.groups).toEqual([
      { id: 'telephony', labelKey: 'settings.domains.telephony-appointments.tabs.telephony', parts: ['lines', 'extensions', 'ivr', 'queues'] },
      { id: 'settings', labelKey: 'settings.domains.telephony-appointments.tabs.settings', parts: ['businessHours', 'recording', 'queueSettings', 'breakReasons'] },
    ])
  })
})

describe('demo telephony hosting restrictions with stale management grants', () => {
  it.each([...SETTINGS_PAGES, ...WRITE_PAGES.filter(path => path.startsWith('/settings/'))])('refuses sensitive settings %s', path => {
    expect(canReachPath(identity(FEATURES, true), path)).toBe(false)
  })
})

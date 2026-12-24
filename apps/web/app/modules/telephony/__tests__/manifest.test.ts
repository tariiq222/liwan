import { describe, expect, it } from 'vitest'
import { canReach, canReachPath, canView, planDenialCode } from '../../../utils/accessPolicy'
import { visibleSettingsPages } from '../../../composables/nav/shellModules'

const CAPABILITIES = ['telephony.use', 'telephony.manage', 'telephony.supervise']
const FEATURES = ['telephony.enabled', 'telephony.queues', 'telephony.ivr']
const identity = (writable: string[], is_demo = false) => ({
  capabilities: CAPABILITIES,
  platform: { readable_features: FEATURES, writable_features: writable, is_demo },
})
const PAGES = ['/calls', '/calls/5', '/calls/routing', '/calls/reports', '/calls/agents', '/settings/apps/telephony', '/settings/apps/telephony/ivr']
const WRITE_PAGES = [
  '/calls/report-schedules/new', '/calls/report-schedules/3/edit',
  '/settings/apps/telephony/lines/new', '/settings/apps/telephony/lines/3/edit',
  '/settings/apps/telephony/queues/new', '/settings/apps/telephony/queues/3/edit',
]

describe.each([false, true])('a tenant that can only read telephony (demo %s)', (is_demo) => {
  const reader = identity([], is_demo)

  it('opens the list, record and settings pages', () => {
    for (const path of PAGES) {
      expect(canReachPath(reader, path), path).toBe(true)
      expect(planDenialCode(reader, path), path).toBeNull()
    }
    expect(visibleSettingsPages(reader).map(({ page }) => page.id)).toContain('telephony')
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
})

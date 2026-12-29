import { afterEach, beforeEach, expect, it } from 'vitest'
import { registerAppManifest, resetRegisteredManifestsForTests } from '~/modules/manifests'
import { MODULE_FEATURES } from '~/modules/registry'
import { canReachPath } from '~/utils/accessPolicy'
import manifest from '../app/modules/platform-center/manifest'

beforeEach(() => registerAppManifest(manifest))
afterEach(() => { resetRegisteredManifestsForTests(); delete MODULE_FEATURES['platform-center'] })
it('requires explicit support authority as well as read access for a direct support visit', () => {
  const path = '/platform-center/workspaces/support/11111111-2222-4333-8444-555555555555'
  const identity = (capabilities: string[]) => ({ capabilities, platform: { readable_features: ['platform_center.enabled'], writable_features: ['platform_center.enabled'] } })
  expect(canReachPath(identity(['platform_center.workspaces.read']), path)).toBe(false)
  expect(canReachPath(identity(['platform_center.workspaces.support.enter']), path)).toBe(false)
  expect(canReachPath(identity(['platform_center.workspaces.read', 'platform_center.workspaces.support.enter']), path)).toBe(true)
})

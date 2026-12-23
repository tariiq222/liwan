import { describe, expect, it } from 'vitest'
import manifest from '../manifest'
import { appManifests, manifestForPath, settingsPartForPath } from '../../manifests'
import { canUse, featureForCapability, featureForPath, MODULE_FEATURES } from '../../registry'
import { canReachPath } from '../../../utils/accessPolicy'
import { visibleShellModules } from '../../../composables/nav/shellModules'

const tenant = (capabilities: string[], features: { readable: string[]; writable: string[] } = { readable: ['subscriptions.enabled'], writable: ['subscriptions.enabled'] }) => ({
  role: 'user', capabilities, platform: { readable_features: features.readable, writable_features: features.writable },
})
const reachable = (path: string, capabilities: string[]) => canReachPath(tenant(capabilities), path)
const closed = { readable: ['hr.enabled'], writable: [] }

describe('subscriptions manifest', () => {
  it('is discovered, owns /subscriptions and the settings page, behind subscriptions.enabled', () => {
    expect(appManifests.map(item => item.id)).toContain('subscriptions')
    expect(manifestForPath('/subscriptions/7')?.id).toBe('subscriptions')
    expect(manifest.feature).toBe('subscriptions.enabled')
    expect(MODULE_FEATURES.subscriptions).toBe('subscriptions.enabled')
    expect(featureForPath('/subscriptions')).toBe('subscriptions.enabled')
    expect(featureForCapability('subscriptions.activate')).toBe('subscriptions.enabled')
    expect(settingsPartForPath('/settings/apps/subscriptions')?.part.id).toBe('defaults')
  })

  it('opens the list and a record to a reader, and the create page to a writer only', () => {
    expect(reachable('/subscriptions', ['subscriptions.read'])).toBe(true)
    expect(reachable('/subscriptions/7', ['subscriptions.read'])).toBe(true)
    expect(reachable('/subscriptions/new', ['subscriptions.read'])).toBe(false)
    expect(reachable('/subscriptions/new', ['subscriptions.read', 'subscriptions.activate', 'subscriptions.end'])).toBe(false)
    expect(reachable('/subscriptions/new', ['subscriptions.read', 'subscriptions.manage'])).toBe(true)
    expect(reachable('/subscriptions', [])).toBe(false)
  })

  it('closes the rail entry and every route without the feature', () => {
    const writer = ['subscriptions.read', 'subscriptions.manage']
    expect(visibleShellModules(tenant(writer)).map(item => item.id)).toContain('subscriptions')
    expect(visibleShellModules(tenant(writer, closed)).map(item => item.id)).not.toContain('subscriptions')
    expect(canReachPath(tenant(writer, closed), '/subscriptions')).toBe(false)
    expect(canReachPath(tenant(writer, closed), '/subscriptions/new')).toBe(false)
    expect(canUse(tenant(writer, { readable: ['subscriptions.enabled'], writable: [] }), 'subscriptions.manage')).toBe(false)
  })

  it('opens the settings page to the settings right', () => {
    expect(reachable('/settings/apps/subscriptions', ['subscriptions.settings.manage'])).toBe(true)
    expect(reachable('/settings/apps/subscriptions', ['subscriptions.read'])).toBe(false)
  })

  it('reads the real capability names: the replaced scaffold capability is gone', () => {
    const declared = JSON.stringify(manifest, (_key, value) => value instanceof RegExp ? value.source : value)
    expect(declared).toContain('subscriptions.read')
    expect(declared).not.toContain('subscriptions.records')
  })

  it('words a seller bell row by its event and falls back to the reference for an unknown one', () => {
    const kind = manifest.bell!.kinds!.find(item => item.kind === 'subscriptions.notice')!
    const t = (key: string) => `<${key}>`
    expect(kind.title!({ event: 'await_invoice', title: 'SUB-00007' }, t)).toBe('<subscriptions.bell.await_invoice> SUB-00007')
    expect(kind.title!({ event: 'from_the_future', title: 'SUB-00007' }, t)).toBe('SUB-00007')
    expect(kind.href({ subscription_id: 7 })).toBe('/subscriptions/7')
  })
})

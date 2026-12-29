import { describe, expect, it } from 'vitest'
import { visibleSettingsDomains, visibleSettingsPages } from '../../../composables/nav/shellModules'
import { visibleChannelTabs } from '../../../composables/inbox/inboxChannelKind'
import { canReachPath, planDenialCode } from '../../../utils/accessPolicy'

const CAPABILITIES = [
  'inbox.conversations.read', 'inbox.conversations.assign', 'inbox.channels.manage', 'inbox.settings.manage', 'inbox.templates.manage',
  'inbox.automation.manage', 'inbox.campaigns.manage', 'inbox.catalog.manage', 'inbox.flows.manage', 'inbox.reports.read',
]
const identity = (features: string[] = [], capabilities = CAPABILITIES) => {
  const enabled = ['inbox.enabled', ...features]
  return { capabilities, platform: { readable_features: enabled, writable_features: enabled } }
}
const HOURS = '/settings/apps/inbox/working-hours'
const MODULES = [
  ['inbox.whatsapp', '/inbox/templates', 'inbox.templates.manage'],
  ['inbox.tiktok', '/settings/apps/inbox/channels/1/shortcuts', 'inbox.channels.manage'],
  ['inbox.team', '/settings/apps/inbox/departments/new', 'inbox.settings.manage'],
  ['inbox.automation', '/settings/apps/inbox/channels/1/automation', 'inbox.automation.manage'],
  ['inbox.campaigns', '/inbox/campaigns', 'inbox.campaigns.manage'],
  ['inbox.catalog', '/inbox/catalog', 'inbox.catalog.manage'],
  ['inbox.flows', '/inbox/flows', 'inbox.flows.manage'],
  ['inbox.reports', '/inbox/reports', 'inbox.reports.read'],
] as const
const parts = (actor: ReturnType<typeof identity>) => visibleSettingsPages(actor).find(({ page }) => page.id === 'inbox')!.parts.map(part => part.id)

describe('customer messages base and independent modules', () => {
  it.each(MODULES)('opens %s alone and closes the others', (feature, path, capability) => {
    const actor = identity([feature])
    expect(canReachPath(actor, path)).toBe(true)
    for (const [other, otherPath] of MODULES) if (other !== feature) expect(canReachPath(actor, otherPath), otherPath).toBe(false)
    expect(canReachPath(identity([feature], []), path), capability).toBe(false)
  })

  it('opens the channel pages of a kind with its module alone', () => {
    for (const page of ['health', 'profile']) {
      expect(canReachPath(identity(['inbox.whatsapp']), `/settings/apps/inbox/channels/1/${page}`), page).toBe(true)
      expect(canReachPath(identity(['inbox.tiktok']), `/settings/apps/inbox/channels/1/${page}`), page).toBe(false)
    }
    for (const page of ['shortcuts', 'import']) {
      expect(canReachPath(identity(['inbox.whatsapp']), `/settings/apps/inbox/channels/1/${page}`), page).toBe(false)
    }
  })

  it('keeps the base with every module off', () => {
    for (const path of ['/inbox', '/inbox/5', '/inbox/canned-replies', '/inbox/rules', '/settings/apps/inbox']) expect(canReachPath(identity([]), path), path).toBe(true)
    for (const id of ['departments', 'agents', 'working-hours', 'auto-messages', 'campaigns']) expect(parts(identity([]))).not.toContain(id)
  })

  it('company hours follow the server any-of', () => {
    for (const feature of ['inbox.automation', 'inbox.campaigns', 'inbox.team']) {
      expect(canReachPath(identity([feature], ['inbox.settings.manage']), HOURS), feature).toBe(true)
      expect(parts(identity([feature], ['inbox.settings.manage'])), feature).toContain('working-hours')
    }
    expect(canReachPath(identity(['inbox.campaigns'], ['inbox.automation.manage']), HOURS)).toBe(true)
    expect(canReachPath(identity(['inbox.campaigns'], ['inbox.channels.manage']), HOURS)).toBe(false)
    expect(canReachPath(identity([], ['inbox.settings.manage']), HOURS)).toBe(false)
    expect(planDenialCode(identity([], ['inbox.settings.manage']), HOURS)).toBe('feature_not_included')
    expect(planDenialCode(identity(['inbox.campaigns'], ['inbox.settings.manage']), HOURS)).toBeNull()
  })

  it('offers an automation manager without automation a settings entry that opens the hours', () => {
    for (const feature of ['inbox.campaigns', 'inbox.team']) {
      const actor = identity([feature], ['inbox.automation.manage'])
      expect(visibleSettingsDomains(actor).map(domain => domain.to), feature).toEqual(['/settings/messaging', HOURS])
      expect(canReachPath(actor, HOURS), feature).toBe(true)
    }
  })

  it('offers Settings > Messaging to whoever the company hours page opens to', () => {
    const general = (actor: ReturnType<typeof identity>) => visibleSettingsPages(actor).find(({ page }) => page.id === 'messaging')?.parts.map(part => part.id) ?? []
    for (const capability of ['inbox.settings.manage', 'inbox.automation.manage']) {
      for (const feature of ['inbox.automation', 'inbox.campaigns', 'inbox.team']) {
        const actor = identity([feature], [capability])
        expect(general(actor), `${capability} ${feature}`).toContain('messaging-general')
        expect(canReachPath(actor, '/settings/messaging'), `${capability} ${feature}`).toBe(true)
      }
      expect(general(identity([], [capability])), capability).toEqual([])
    }
    expect(general(identity(['inbox.campaigns'], ['inbox.channels.manage']))).not.toContain('messaging-general')
  })

  it('channel tabs follow the kind module', () => {
    const all = { whatsapp: true, tiktok: true, automation: true, canTemplates: true, canChannels: true, canAutomation: true }
    expect(visibleChannelTabs('tiktok', { ...all, tiktok: false })).toEqual(['details', 'automation'])
    expect(visibleChannelTabs('whatsapp', { ...all, whatsapp: false })).toEqual(['details'])
  })
})

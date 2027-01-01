import { describe, expect, it } from 'vitest'
import { visibleSettingsDomains, visibleSettingsPages } from '../../../composables/nav/shellModules'
import { visibleChannelTabs } from '../../../composables/inbox/inboxChannelKind'
import { canReach, canReachPath } from '../../../utils/accessPolicy'

const CAPABILITIES = [
  'inbox.conversations.read', 'inbox.conversations.assign', 'inbox.channels.manage', 'inbox.settings.manage', 'inbox.templates.manage',
  'inbox.automation.manage', 'inbox.campaigns.manage', 'inbox.catalog.manage', 'inbox.flows.manage', 'inbox.reports.read',
]
const identity = (features: string[] = [], capabilities = CAPABILITIES) => {
  const enabled = ['inbox.enabled', ...features]
  return { capabilities, platform: { readable_features: enabled, writable_features: enabled } }
}
const HOURS = '/inbox/rules?node=hours'
const MODULES = [
  ['inbox.whatsapp', '/inbox/templates', 'inbox.templates.manage'],
  ['inbox.tiktok', '/settings/apps/inbox/channels/1/import', 'inbox.channels.manage'],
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
    expect(canReachPath(identity(['inbox.whatsapp']), '/settings/apps/inbox/channels/1/import')).toBe(false)
  })

  it('keeps the base with every module off', () => {
    for (const path of ['/inbox', '/inbox/5', '/inbox/canned-replies', '/inbox/rules', '/settings/apps/inbox']) expect(canReachPath(identity([]), path), path).toBe(true)
    for (const id of ['teams', 'agents', 'working-hours', 'auto-messages', 'campaigns']) expect(parts(identity([]))).not.toContain(id)
  })

  it('company hours follow the server any-of', () => {
    for (const feature of ['inbox.automation', 'inbox.campaigns', 'inbox.team']) {
      expect(canReach(identity([feature], ['inbox.settings.manage']), 'inbox.settings.manage', HOURS), feature).toBe(true)
      expect(parts(identity([feature], ['inbox.settings.manage'])), feature).toContain('working-hours')
    }
    expect(canReach(identity(['inbox.campaigns'], ['inbox.automation.manage']), 'inbox.automation.manage', HOURS)).toBe(true)
    expect(parts(identity(['inbox.campaigns'], ['inbox.channels.manage']))).not.toContain('working-hours')
    expect(canReach(identity([], ['inbox.settings.manage']), 'inbox.settings.manage', HOURS)).toBe(false)
    // The page itself stays open: its other steps follow their own modules.
    expect(canReachPath(identity([], ['inbox.settings.manage']), HOURS)).toBe(true)
  })

  it('keeps the teams and the agents with the team module', () => {
    expect(parts(identity(['inbox.team']))).toEqual(expect.arrayContaining(['teams', 'agents']))
    expect(parts(identity(['inbox.automation', 'inbox.campaigns']))).not.toContain('teams')
    expect(parts(identity(['inbox.team'], ['inbox.channels.manage']))).not.toContain('teams')
  })

  it('links to the teams only while the board draws them', () => {
    const TEAMS = '/inbox/rules?node=general'
    const tenant = (readable: string[], writable: string[], included = readable) => ({ capabilities: ['inbox.settings.manage'], entitlements: Object.fromEntries(['inbox.enabled', ...included].map(feature => [feature, true])), platform: { readable_features: ['inbox.enabled', ...readable], writable_features: writable } })
    // Switched off and kept for reading: the board draws no team.
    const off = tenant(['inbox.team'], ['inbox.enabled'], [])
    expect(parts(off)).not.toContain('teams')
    expect(canReach(off, 'inbox.settings.manage', TEAMS)).toBe(false)
    expect(canReachPath(off, '/inbox/rules')).toBe(true)
    // A tenant that can only read keeps the teams its policy has, and no others.
    expect(parts(tenant(['inbox.team'], []))).toContain('teams')
    expect(parts(tenant(['inbox.team'], [], []))).not.toContain('teams')
    expect(parts(tenant(['inbox.team'], ['inbox.enabled', 'inbox.team']))).toContain('teams')
  })

  it('keeps the automatic messages with the automation module', () => {
    expect(parts(identity(['inbox.automation']))).toContain('auto-messages')
    expect(parts(identity(['inbox.campaigns', 'inbox.team']))).not.toContain('auto-messages')
  })

  it('offers an automation manager without automation a settings entry that opens the hours', () => {
    for (const feature of ['inbox.campaigns', 'inbox.team']) {
      const actor = identity([feature], ['inbox.automation.manage'])
      expect(visibleSettingsDomains(actor).map(domain => domain.to), feature).toEqual(['/settings/messaging', HOURS])
      expect(canReach(actor, 'inbox.automation.manage', HOURS), feature).toBe(true)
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
    const all = { whatsapp: true, tiktok: true, canTemplates: true, canChannels: true }
    expect(visibleChannelTabs('tiktok', { ...all, tiktok: false })).toEqual(['details'])
    expect(visibleChannelTabs('whatsapp', { ...all, whatsapp: false })).toEqual(['details'])
  })
})

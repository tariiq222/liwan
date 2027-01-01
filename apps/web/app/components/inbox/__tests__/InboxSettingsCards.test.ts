import { readFileSync } from 'node:fs'
import { InboxCampaignSettingsPatchSchema, InboxConsentPolicySchema, InboxSettingsPatchSchema, type InboxCampaignSettings, type InboxSettings } from '@liwan/contracts'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { useInboxSharedBox, useInboxTeamOpen } from '../../../composables/inbox/inboxFeatures'
import { identity } from '../../../utils/__tests__/renderGated'

const policyFile = new URL('../InboxPolicyCard.vue', import.meta.url).pathname
const campaignFile = new URL('../campaigns/InboxCampaignSettingsCard.vue', import.meta.url).pathname

const policy = (overrides: Partial<InboxSettings> = {}): InboxSettings => ({
  visibility_policy: 'team', auto_close_hours: 72, retention_months: 24, assignment_policy: 'manual', first_response_alert_minutes: 0,
  report_retention_months: 36, agent_shifts_enabled: false, unavailable_release: 'keep', ...overrides,
})
/** What the card holds: every other inbox setting is edited on the board. */
const own = (overrides: Partial<InboxSettings> = {}) => {
  const { visibility_policy, retention_months, report_retention_months } = policy(overrides)
  return { visibility_policy, retention_months, report_retention_months }
}
const campaigns = (overrides: Partial<InboxCampaignSettings> = {}): InboxCampaignSettings => ({
  consent_policy: 'opted_in_only', default_country_code: null, keyword_opt_out: true, stop_keywords: ['stop'], start_keywords: [],
  stop_reply: null, start_reply: null, default_daily_cap: 0, ...overrides,
})

type CardProps<Settings> = { settings: Settings; canEdit?: boolean; reloadSettings?: () => Promise<Settings> }

// The component script is compiled and run against stubbed composables, as the other card tests do.
function mountCard<Settings>(filename: string, props: CardProps<Settings>, bindings: Record<string, unknown>) {
  const supportLocked = bindings.supportLocked ?? false
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'inbox-settings-card' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const mutateAsync = vi.fn()
  vi.stubGlobal('computed', Vue.computed)
  vi.stubGlobal('useMe', () => ({ me: Vue.ref(bindings.me ?? identity(true)) }))
  const all = {
    _defineComponent: Vue.defineComponent, computed: Vue.computed, ApiError, useSettingsForm, useInboxTeamOpen, useInboxSharedBox,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useApprovalSettingsLock: () => ({ locked: Vue.ref(supportLocked), reason: Vue.ref(supportLocked ? 'LOCKED' : undefined) }),
    useUpdateInboxSettings: () => ({ mutateAsync }), useUpdateInboxCampaignSettings: () => ({ mutateAsync }),
    InboxSettingsPatchSchema, InboxCampaignSettingsPatchSchema, InboxConsentPolicySchema, ...bindings,
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(all), code)(...Object.values(all))
  const card = component.setup(Vue.reactive({ canEdit: true, reloadSettings: vi.fn(), ...props }), { expose: () => {}, emit: () => {} })
  return { card, mutateAsync }
}
const mountPolicy = (props: CardProps<InboxSettings>, supportLocked = false, me = identity(true)) => mountCard(policyFile, props, { supportLocked, me })
const mountCampaigns = (props: CardProps<InboxCampaignSettings>) => mountCard(campaignFile, props, {})

beforeEach(() => { vi.stubGlobal('useI18n', () => ({ t: (key: string) => key })) })

describe('the inbox settings cards', () => {
  it('are shared settings cards that keep their anchors and own no button or toast', () => {
    for (const [file, id] of [[policyFile, 'policy'], [campaignFile, 'campaigns']] as const) {
      const source = readFileSync(file, 'utf8')
      expect(source, file).toContain(`<SharedSettingsCard id="${id}"`)
      for (const old of ['<UButton', 'useToast', '<SharedFormSection', '<form', 'SharedUnsavedChanges']) expect(source, `${file} ${old}`).not.toContain(old)
    }
  })
})

describe('InboxPolicyCard', () => {
  it('disables only the visibility choice for a locked support account, with the reason', () => {
    const template = parse(readFileSync(policyFile, 'utf8'), { filename: policyFile }).descriptor.template!.content
    expect(template).toMatch(/:disabled-reason="supportReason"[\s\S]*?:disabled="locked \|\| supportLocked" data-testid="inbox-visibility"/)
    expect([...template.matchAll(/supportLocked/g)]).toHaveLength(1)
    const { card } = mountPolicy({ settings: policy() }, true)
    expect(card.supportReason.value).toBe('LOCKED')
    expect(card.locked.value).toBe(false)
  })

  it('saves its own policies through its save, never a setting of the board, and adopts the answer', async () => {
    const team = { assignment_policy: 'round_robin', agent_shifts_enabled: true, unavailable_release: 'release' } as const
    const { card, mutateAsync } = mountPolicy({ settings: policy(team) })
    mutateAsync.mockResolvedValue(policy({ ...team, visibility_policy: 'all' }))
    card.draft.value.visibility_policy = 'all'
    expect(card.state.value.dirty).toBe(true)
    await card.save()
    expect(mutateAsync).toHaveBeenCalledWith(own({ visibility_policy: 'all' }))
    expect(card.state.value.dirty).toBe(false)
  })

  it('saves nothing while unchanged and reverts an edit', async () => {
    const { card, mutateAsync } = mountPolicy({ settings: policy() })
    await card.save()
    expect(mutateAsync).not.toHaveBeenCalled()
    card.draft.value.retention_months = 5
    card.revert()
    expect(card.draft.value.retention_months).toBe(24)
  })

  it('refuses a value the contract rejects, inside the card', async () => {
    const { card, mutateAsync } = mountPolicy({ settings: policy() })
    card.draft.value.retention_months = 9999
    await card.save()
    expect(mutateAsync).not.toHaveBeenCalled()
    expect(card.state.value.message).toBe('errors.generic')
  })

  it('locks on a 409 until the current values are reloaded', async () => {
    const reloadSettings = vi.fn(async () => policy({ retention_months: 60 }))
    const { card, mutateAsync } = mountPolicy({ settings: policy(), reloadSettings })
    mutateAsync.mockRejectedValue(new ApiError(409, 'conflict', 'stale'))
    card.draft.value.report_retention_months = 48
    await card.save()
    expect(card.state.value.conflict).toBe(true)
    await card.reload()
    expect(card.state.value.conflict).toBe(false)
    expect(card.draft.value.retention_months).toBe(60)
  })

  describe('while the team module is off', () => {
    const TEAM_OFF = identity(true, undefined, [], ['inbox.team'])
    const offered = (card: { policyItems: Vue.Ref<{ value: string }[]> }) => card.policyItems.value.map(({ value }) => value)

    it('offers no team visibility, and shows a stored one as what it does now: everyone', () => {
      const { card } = mountPolicy({ settings: policy() }, false, TEAM_OFF)
      expect(offered(card)).toEqual(['assigned_only', 'all'])
      expect(card.visibility.value).toBe('all')
      expect(card.state.value.dirty).toBe(false)
      expect(mountPolicy({ settings: policy({ visibility_policy: 'assigned_only' }) }, false, TEAM_OFF).card.visibility.value).toBe('assigned_only')
    })

    it('leaves the stored value out of a save of another field', async () => {
      const { card, mutateAsync } = mountPolicy({ settings: policy() }, false, TEAM_OFF)
      mutateAsync.mockResolvedValue(policy({ retention_months: 12 }))
      card.draft.value.retention_months = 12
      await card.save()
      expect(mutateAsync).toHaveBeenCalledExactlyOnceWith({ retention_months: 12, report_retention_months: 36 })
      expect(card.state.value.dirty).toBe(false)
    })

    it('sends another choice, and going back to the shown one is no change', async () => {
      const { card, mutateAsync } = mountPolicy({ settings: policy() }, false, TEAM_OFF)
      card.visibility.value = 'assigned_only'
      expect(card.visibility.value).toBe('assigned_only')
      card.visibility.value = 'all'
      expect(card.state.value.dirty).toBe(false)
      card.visibility.value = 'assigned_only'
      mutateAsync.mockResolvedValue(policy({ visibility_policy: 'assigned_only' }))
      await card.save()
      expect(mutateAsync).toHaveBeenCalledExactlyOnceWith(own({ visibility_policy: 'assigned_only' }))
      // Where no team is stored, everyone is a choice like any other.
      const other = mountPolicy({ settings: policy({ visibility_policy: 'assigned_only' }) }, false, TEAM_OFF).card
      other.visibility.value = 'all'
      expect([other.draft.value.visibility_policy, other.state.value.dirty]).toEqual(['all', true])
    })

    it('keeps the team visibility, disabled, on a tenant that can only read', () => {
      const { card } = mountPolicy({ settings: policy(), canEdit: false }, false, identity(false))
      expect(offered(card)).toEqual(['assigned_only', 'team', 'all'])
      expect([card.visibility.value, card.locked.value]).toEqual(['team', true])
    })
  })

  it('disables every field for a viewer', () => {
    const { card } = mountPolicy({ settings: policy(), canEdit: false })
    expect(card.locked.value).toBe(true)
  })
})

describe('InboxCampaignSettingsCard', () => {
  it('writes the draft back as the settings shape', async () => {
    const { card, mutateAsync } = mountCampaigns({ settings: campaigns() })
    mutateAsync.mockResolvedValue(campaigns({ default_country_code: '966', stop_reply: 'Done' }))
    card.draft.value.countryCode = ' 966 '
    card.draft.value.stopReplyOn = true
    card.draft.value.stopReply = ' Done '
    await card.save()
    expect(mutateAsync).toHaveBeenCalledWith(campaigns({ default_country_code: '966', stop_reply: 'Done' }))
    expect(card.state.value.dirty).toBe(false)
  })

  it('refuses an invalid country code inside the card', async () => {
    const { card, mutateAsync } = mountCampaigns({ settings: campaigns() })
    card.draft.value.countryCode = '0'
    await card.save()
    expect(mutateAsync).not.toHaveBeenCalled()
    expect(card.state.value.message).toBe('errors.generic')
  })

  it('shows the server refusal inside the card and keeps the draft', async () => {
    const { card, mutateAsync } = mountCampaigns({ settings: campaigns() })
    mutateAsync.mockRejectedValue(new ApiError(422, 'invalid', 'country code refused'))
    card.draft.value.dailyCap = 50
    await card.save()
    expect(card.state.value.message).toBe('country code refused')
    expect(card.draft.value.dailyCap).toBe(50)
  })
})

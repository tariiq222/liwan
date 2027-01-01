import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { CAPABILITIES, answer, identity, renderGated, type GatedCase } from '../../../utils/__tests__/renderGated'

// TikTok sends the welcome, the suggested questions and the chat prompts itself, so they go on after its module is off.
// The board shows no channel of an off kind: the channel's own page is where they are switched off.
const OFF = ['inbox.tiktok']
const KEYS = ['inbox-tiktok-off-welcome', 'inbox-tiktok-off-question', 'inbox-tiktok-off-prompt']
const welcome = { enabled: true, idle_days: 3, content: { body: ' Hello ' } }
const channel = (extra = {}) => ({ id: 4, kind: 'tiktok', tiktok_questions_enabled: true, tiktok_prompts_enabled: true, ...extra })

function screen({ retained = OFF, writable = true, props = channel(), stored = welcome as object, ...gated }: Partial<GatedCase> & { writable?: boolean; stored?: object } = {}) {
  const save = vi.fn()
  const enable = vi.fn()
  const asked: unknown[] = []
  return renderGated({
    file: 'components/inbox/InboxTikTokTurnOff.vue', props: { channel: props }, retained, ...gated,
    hooks: {
      useInboxChannelAutomation: ((id: () => unknown) => { asked.push(id()); return answer(id() ? { welcome: stored } : undefined) }) as never,
      useSaveInboxChannelAutomation: () => ({ ...answer(), mutate: save }), useEnableInboxTikTokShortcuts: () => ({ ...answer(), mutate: enable }), ...gated.hooks,
    },
  }, writable).then(drawn => ({
    save, enable, asked, drawn,
    shown: KEYS.filter(key => drawn.control(key).length),
    disabled: KEYS.filter(key => drawn.control(key)[0]?.attrs.disabled),
    click: (key: string) => (drawn.control(key)[0]!.attrs.onClick as () => void)(),
  }))
}

describe('switching off what TikTok sends by itself', () => {
  it('offers it for what is on, only while the module is off', async () => {
    const off = await screen()
    expect([off.shown, off.disabled]).toEqual([KEYS, []])
    expect(off.drawn.child('SharedRecordSection')[0]!.attrs.description).toBe('inbox.tiktok.turnOff.hint')
    const on = await screen({ retained: [] })
    expect([on.shown, on.drawn.child('SharedRecordSection'), on.asked]).toEqual([[], [], [null]])
  })

  it('leaves out what is off already, and says nothing when nothing is on', async () => {
    expect((await screen({ props: channel({ tiktok_prompts_enabled: false }), stored: { ...welcome, enabled: false } })).shown).toEqual([KEYS[1]])
    const none = await screen({ props: channel({ tiktok_questions_enabled: false, tiktok_prompts_enabled: false }), stored: { ...welcome, enabled: false } })
    expect(none.drawn.child('SharedRecordSection')).toEqual([])
  })

  it('switches each one off, and sends the stored welcome back untouched', async () => {
    const { click, save, enable } = await screen()
    click(KEYS[0]!)
    expect(save).toHaveBeenCalledExactlyOnceWith({ welcome: { enabled: false, idle_days: 3, content: { body: ' Hello ' } } }, expect.any(Object))
    click(KEYS[1]!)
    click(KEYS[2]!)
    expect(enable.mock.calls.map(([body]) => body)).toEqual([{ kind: 'question', enabled: false }, { kind: 'prompt', enabled: false }])
  })

  it('offers each one to who may change it', async () => {
    const channels = await screen({ capabilities: ['inbox.channels.manage'] })
    expect([channels.shown, channels.asked]).toEqual([[KEYS[1], KEYS[2]], [null]])
    expect((await screen({ capabilities: ['inbox.automation.manage'] })).shown).toEqual([KEYS[0]])
  })

  it('shows the welcome disabled, with the reason, while the automation module is off too', async () => {
    const both = await screen({ retained: [...OFF, 'inbox.automation'] })
    expect([both.shown, both.disabled]).toEqual([KEYS, [KEYS[0]]])
    expect(both.drawn.child('SharedSettingRow').map(row => row.attrs.disabledReason)).toEqual(['errors.codes.feature_not_included', undefined, undefined])
  })

  it('shows them disabled in a demo and on a tenant that can only read', async () => {
    const me = identity(true, CAPABILITIES, [], OFF)
    const demo = await screen({ hooks: { useMe: () => ({ me: Vue.ref({ ...me, platform: { ...me.platform, is_demo: true } }) }) } })
    expect([demo.shown, demo.disabled]).toEqual([KEYS, KEYS])
    const reader = await screen({ writable: false, retained: [], featuresOff: OFF })
    expect([reader.shown, reader.disabled]).toEqual([KEYS, KEYS])
  })

  it('says when the welcome cannot be read', async () => {
    const failed = await screen({
      props: channel({ tiktok_questions_enabled: false, tiktok_prompts_enabled: false }),
      hooks: { useInboxChannelAutomation: () => ({ ...answer(), error: Vue.ref(new Error('down')) }) },
    })
    expect(failed.drawn.child('SharedErrorState')).toHaveLength(1)
  })

  it('stands on the page of a TikTok channel', async () => {
    const page = async (kind: string) => (await renderGated({
      file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' }, retained: OFF,
      data: { useInboxChannel: { ...channel({ kind }), company_id: 1, name: 'Shop', state: 'connected', connection: { id: 2, provider: 'tiktok', state: 'connected', label: 'x' }, team: null }, useInboxChannelAccounts: { items: [] } },
      hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
    }, true)).child('InboxTikTokTurnOff').map(found => (found.attrs.channel as { id: number }).id)
    expect(await page('tiktok')).toEqual([4])
    expect(await page('whatsapp')).toEqual([])
  })
})

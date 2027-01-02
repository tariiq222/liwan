import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderGated } from '../../../utils/__tests__/renderGated'

// TikTok sends the welcome, the suggested questions and the chat prompts itself. The server stops them with the TikTok
// module and restores them with it; the channel's page only says where each one stands.
const pause = (type: string, state: string, error: string | null = null) => ({ type, state, error })

const screen = (pauses: object[]) => renderGated({ file: 'components/inbox/InboxTikTokPauses.vue', props: { channel: { tiktok_pauses: pauses } } }, true)

describe('what TikTok sends by itself, while its module stops or restores it', () => {
  it('draws nothing when nothing is held', async () => {
    expect((await screen([])).child('SharedRecordSection')).toEqual([])
  })

  it('names each held message with its state, and offers no control', async () => {
    const drawn = await screen([pause('welcome', 'stopping'), pause('question', 'stopped'), pause('prompt', 'restoring')])
    expect(drawn.child('SharedSettingRow').map(row => [row.attrs.label, row.attrs.description])).toEqual([
      ['inbox.automation.welcome.title', 'inbox.tiktok.pauses.hint.stopping'],
      ['inbox.tiktok.shortcuts.question.title', 'inbox.tiktok.pauses.hint.stopped'],
      ['inbox.tiktok.shortcuts.prompt.title', 'inbox.tiktok.pauses.hint.restoring'],
    ])
    expect(drawn.child('SharedStatusBadge').map(badge => badge.attrs.label)).toEqual([
      'inbox.tiktok.pauses.state.stopping', 'inbox.tiktok.pauses.state.stopped', 'inbox.tiktok.pauses.state.restoring',
    ])
    expect(drawn.child('UButton')).toEqual([])
    expect(drawn.child('UAlert')).toEqual([])
  })

  it('shows the error of the last attempt', async () => {
    const drawn = await screen([pause('welcome', 'stopping', 'TikTok refused'), pause('question', 'stopped')])
    expect(drawn.child('UAlert').map(alert => [alert.attrs.title, alert.attrs.description])).toEqual([['inbox.tiktok.pauses.failed', 'TikTok refused']])
  })

  it('stands on the page of a TikTok channel', async () => {
    const page = async (kind: string) => (await renderGated({
      file: 'pages/settings/apps/inbox/channels/[id]/index.vue', params: { id: '4' },
      data: { useInboxChannel: { id: 4, kind, tiktok_pauses: [], company_id: 1, name: 'Shop', state: 'connected', connection: { id: 2, provider: 'tiktok', state: 'connected', label: 'x' }, team: null }, useInboxChannelAccounts: { items: [] } },
      hooks: { useInboxProviderError: () => ({ providerText: String }), useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) },
    }, true)).child('InboxTikTokPauses').length
    expect([await page('tiktok'), await page('whatsapp')]).toEqual([1, 0])
  })

  it('stands in the TikTok panel of the flow board, where the welcome is switched on', async () => {
    const held = [pause('welcome', 'restoring', 'TikTok refused')]
    const drawn = await renderGated({
      file: 'components/inbox/board/panels/Tiktok.vue', props: { channelId: 4, readonly: false }, data: { useInboxChannel: { tiktok_pauses: held } },
    }, true)
    expect(drawn.child('InboxTikTokPauses').map(item => item.attrs.channel)).toEqual([{ tiktok_pauses: held }])
  })
})

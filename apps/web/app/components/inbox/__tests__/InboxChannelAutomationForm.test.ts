import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { TIKTOK_SURVEY_QUESTION_MAX, TIKTOK_WELCOME_MAX, automationToDraft, automationWrite } from '../../../composables/inbox/inboxAutomation'
import { mountScript } from './scriptHarness'

const filename = new URL('../InboxChannelAutomationForm.vue', import.meta.url)

// A stored automation whose survey question is longer than TikTok's 40-character card title: the contract still
// accepts it (up to 1024), so only the form's own TikTok check keeps such a survey from being saved and never sent.
const automation = (question: string) => ({
  welcome: { enabled: false, idle_days: 0, content: null },
  away: { enabled: false, repeat_hours: 4, content: null },
  csat: { enabled: true, question, good: 'ممتاز', neutral: 'مقبول', bad: 'سيئ' },
})

function mount(kind: 'whatsapp' | 'tiktok', auto: Record<string, unknown>, kindOff = false) {
  const save = vi.fn()
  const { state } = mountScript(filename, {
    InboxAutoContentEditor: {},
    InboxChannelOffNotice: {},
    useInboxChannelKindOff: () => Vue.ref(kindOff),
    automationToDraft,
    automationWrite,
    TIKTOK_SURVEY_QUESTION_MAX,
    TIKTOK_WELCOME_MAX,
    useSaveInboxChannelAutomation: () => ({ mutate: save, isPending: false }),
  }, { channelId: 5, automation: auto, kind })
  return { state, save }
}

describe('InboxChannelAutomationForm', () => {
  it('sends the stored TikTok welcome back unchanged while TikTok is off, with the edits of the rest', () => {
    // A stored welcome the editor would rewrite (spaces around the text): a changed text is what the server refuses.
    const welcome = { enabled: true, idle_days: 0, content: { body: ' أهلًا ' } }
    const { state, save } = mount('tiktok', { ...automation('كيف كانت تجربتك معنا؟'), welcome }, true)
    state.draft.away.enabled = true
    state.draft.away.content.body = 'نعود قريبًا'
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ welcome, away: { enabled: true, repeat_hours: 4, content: { body: 'نعود قريبًا' } } }), expect.anything())
  })

  it('keeps the welcome of a WhatsApp channel editable while WhatsApp is off, since LiwanOS sends it itself', () => {
    const { state, save } = mount('whatsapp', automation('كيف كانت تجربتك معنا؟'), true)
    state.draft.welcome.enabled = true
    state.draft.welcome.content.body = 'أهلًا'
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ welcome: { enabled: true, idle_days: 0, content: { body: 'أهلًا' } } }), expect.anything())
  })

  it('refuses to save a TikTok survey whose question exceeds the card-title limit, and says why', () => {
    const { state, save } = mount('tiktok', automation('س'.repeat(TIKTOK_SURVEY_QUESTION_MAX + 5)))
    state.draft.csat.good = 'ممتازة' // a real edit, so only the too-long question can block the save
    expect(state.dirty).toBe(true)
    expect(state.csatTooLong).toBe(true)
    state.submit()
    expect(save).not.toHaveBeenCalled()
  })

  it('saves the same survey on WhatsApp, which carries no card-title limit', () => {
    const { state, save } = mount('whatsapp', automation('س'.repeat(TIKTOK_SURVEY_QUESTION_MAX + 5)))
    state.draft.csat.good = 'ممتازة'
    expect(state.csatTooLong).toBe(false)
    state.submit()
    expect(save).toHaveBeenCalledTimes(1)
    expect(save.mock.calls[0]![0]).toMatchObject({ csat: { enabled: true, question: 'س'.repeat(TIKTOK_SURVEY_QUESTION_MAX + 5) } })
  })

  it('saves a TikTok survey whose question fits the card title', () => {
    const { state, save } = mount('tiktok', automation('كيف كانت تجربتك معنا؟'))
    state.draft.csat.good = 'ممتازة'
    expect(state.csatTooLong).toBe(false)
    state.submit()
    expect(save).toHaveBeenCalledTimes(1)
  })
})

describe('Twilio automatic messages', () => {
  it.each(['welcome', 'away'] as const)('blocks overlong %s content, preserves the draft, and saves valid text', (purpose) => {
    const { state, save } = mount('whatsapp', { ...automation('كيف كانت تجربتك معنا؟'), provider: 'twilio', has_meta: false })
    state.draft[purpose].enabled = true
    const original = 'س'.repeat(1601)
    state.draft[purpose].content.body = original
    state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.draft[purpose].content.body).toBe(original)
    state.draft[purpose].content.body = 'أهلًا'
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({ [purpose]: expect.objectContaining({ content: { body: 'أهلًا' } }) }), expect.anything())
  })

  it('disables an existing Twilio message while retaining its unsupported content', () => {
    const body = 'س'.repeat(1601)
    const { state, save } = mount('whatsapp', {
      ...automation('كيف كانت تجربتك معنا؟'), provider: 'twilio', has_meta: false,
      welcome: { enabled: true, idle_days: 0, content: { body } },
    })
    state.draft.welcome.enabled = false
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({
      welcome: { enabled: false, idle_days: 0, content: { body } },
    }), expect.anything())
  })

  it('preserves an unsupported interactive header for correction and saves the revised buttons', () => {
    const { state, save } = mount('whatsapp', { ...automation('كيف كانت تجربتك معنا؟'), provider: 'twilio', has_meta: false })
    state.draft.welcome.enabled = true
    const content = state.draft.welcome.content
    content.mode = 'interactive'
    Object.assign(content.interactive, { header: 'عنوان', body: 'اختر', buttons: ['حجز'] })
    state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(content.interactive.header).toBe('عنوان')
    content.interactive.header = ''
    state.submit()
    expect(save).toHaveBeenCalledWith(expect.objectContaining({
      welcome: expect.objectContaining({ content: { interactive: expect.objectContaining({ type: 'buttons', header: null }) } }),
    }), expect.anything())
  })
})

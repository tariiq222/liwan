import { describe, expect, it } from 'vitest'
import type { InboxFlow, InboxInteractive, InboxRule } from '@liwan/contracts'
import {
  autoContentToDraft, automationBlockWrite, automationToDraft, weekSummary, buildAutoContent, draftToHours, emptyAutoContentDraft, emptyHoursDraft, emptyRuleDraft,
  flowInputFields, hoursToDraft, hoursValid, overlappingWeekdays, ruleCondition, ruleProblem, ruleReplyPreview, ruleToDraft, ruleWrite, ruleWriteCandidate, timezoneChoices,
} from '../inboxAutomation'
import { buildInteractive, emptyInteractiveDraft, interactiveToDraft } from '../inboxInteractive'
import { emptyCommerceDraft } from '../inboxCommerce'

const BUTTONS: InboxInteractive = { type: 'buttons', body: 'اختر', header: null, footer: 'عيادة', buttons: [{ id: 'btn_1', title: 'حجز' }, { id: 'btn_2', title: 'استفسار' }] }

describe('working hours draft', () => {
  const hours = {
    timezone: 'Asia/Riyadh',
    days: [{ weekday: 6, from: '09:00', to: '12:00' }, { weekday: 6, from: '14:00', to: '17:00' }, { weekday: 0, from: '08:00', to: '16:00' }],
    holidays: [{ name: 'اليوم الوطني', date_from: '2026-09-23', date_to: '2026-09-23' }],
  }

  it('groups the ranges by weekday and gives the same hours back', () => {
    const draft = hoursToDraft(hours)
    expect(draft.week[6]).toHaveLength(2)
    expect(draft.week[0]).toEqual([{ from: '08:00', to: '16:00' }])
    expect(draft.week[2]).toEqual([])
    expect(draftToHours(draft).days).toEqual(expect.arrayContaining(hours.days))
    expect(draftToHours(draft).holidays).toEqual(hours.holidays)
  })

  it('is valid with no range at all (always open) and rejects a range that ends before it starts', () => {
    expect(hoursValid(emptyHoursDraft())).toBe(true)
    const draft = hoursToDraft(hours)
    draft.week[1] = [{ from: '17:00', to: '09:00' }]
    expect(hoursValid(draft)).toBe(false)
  })

  it('finds the days whose ranges overlap', () => {
    const draft = emptyHoursDraft()
    draft.week[3] = [{ from: '09:00', to: '13:00' }, { from: '12:00', to: '17:00' }]
    draft.week[4] = [{ from: '09:00', to: '12:00' }, { from: '12:00', to: '17:00' }]
    expect(overlappingWeekdays(draft)).toEqual([3])
    expect(hoursValid(draft)).toBe(false)
  })

  it('keeps a saved timezone that is not in the short list', () => {
    expect(timezoneChoices('Asia/Riyadh')).not.toContain('Pacific/Auckland')
    expect(timezoneChoices('Pacific/Auckland')[0]).toBe('Pacific/Auckland')
  })
})

describe('automatic message content', () => {
  it('builds text, trimmed, and nothing for an empty text', () => {
    const draft = { ...emptyAutoContentDraft(), body: '  أهلًا  ' }
    expect(buildAutoContent(draft)).toEqual({ body: 'أهلًا' })
    expect(buildAutoContent(emptyAutoContentDraft())).toBeNull()
  })

  it('round-trips an interactive message through the builder draft', () => {
    const draft = autoContentToDraft({ interactive: BUTTONS })
    expect(draft.mode).toBe('interactive')
    expect(draft.interactive.buttons).toEqual(['حجز', 'استفسار'])
    expect(buildAutoContent(draft)).toEqual({ interactive: BUTTONS })
  })

  it('keeps a TikTok automatic message to a text or a button card', () => {
    expect(buildAutoContent({ ...emptyAutoContentDraft(), body: 'أهلًا' }, 'tiktok')).toEqual({ body: 'أهلًا' })
    const card = { ...emptyInteractiveDraft(), body: 'عنوان البطاقة', buttons: ['حجز', 'استفسار'] }
    expect(buildAutoContent({ ...emptyAutoContentDraft(), mode: 'interactive', interactive: card }, 'tiktok')).toEqual({
      interactive: { type: 'buttons', body: 'عنوان البطاقة', header: null, footer: null, buttons: [{ id: 'btn_1', title: 'حجز' }, { id: 'btn_2', title: 'استفسار' }] },
    })
    expect(buildAutoContent({ ...emptyAutoContentDraft(), mode: 'interactive', interactive: { ...emptyInteractiveDraft(), body: 'س'.repeat(41), buttons: ['حجز'] } }, 'tiktok')).toBeNull()
  })

  it('reads a list and a link back into drafts the builder accepts', () => {
    const list: InboxInteractive = { type: 'list', body: 'الفروع', header: null, footer: null, button: 'الفروع', sections: [{ title: null, rows: [{ id: 'row_1', title: 'الملقا', description: 'صباحًا' }] }] }
    expect(buildInteractive(interactiveToDraft(list))).toEqual(list)
    const link: InboxInteractive = { type: 'cta_url', body: 'التعليمات', header: null, footer: null, display_text: 'افتح', url: 'https://example.test/a' }
    expect(buildInteractive(interactiveToDraft(link))).toEqual(link)
    expect(buildAutoContent({ ...emptyAutoContentDraft(), mode: 'interactive', interactive: emptyInteractiveDraft() })).toBeNull()
  })
})

describe('TikTok automatic messages', () => {
  const stored = {
    welcome: { enabled: true, idle_days: 0, content: { body: 'أهلًا بك' } },
    away: { enabled: false, repeat_hours: 12, content: null },
    csat: { enabled: false, question: 'كيف كانت تجربتك معنا؟', good: 'ممتاز', neutral: 'مقبول', bad: 'سيئ' },
  }
  const draft = () => automationToDraft(stored)

  it('keeps the welcome a text of up to 250 characters', () => {
    expect(automationBlockWrite(draft(), 'welcome', 'tiktok')).toMatchObject({ welcome: { content: { body: 'أهلًا بك' } } })
    const tooLong = draft()
    tooLong.welcome.content = { ...emptyAutoContentDraft(), body: 'س'.repeat(251) }
    expect(automationBlockWrite(tooLong, 'welcome', 'tiktok')).toBeNull()
    const interactive = draft()
    interactive.welcome.content = { ...emptyAutoContentDraft(), mode: 'interactive', interactive: { ...emptyInteractiveDraft(), body: 'اختر', buttons: ['حجز'] } }
    expect(automationBlockWrite(interactive, 'welcome', 'tiktok')).toBeNull()
  })

  it('sends the away message as a button card', () => {
    const away = draft()
    away.away.enabled = true
    away.away.content = { ...emptyAutoContentDraft(), mode: 'interactive', interactive: { ...emptyInteractiveDraft(), body: 'خارج الدوام', buttons: ['حجز'] } }
    expect(automationBlockWrite(away, 'away', 'tiktok')).toMatchObject({ away: { content: { interactive: { type: 'buttons', body: 'خارج الدوام' } } } })
  })

  it('carries no products in the away message: TikTok sends a text or a button card only', () => {
    const away = draft()
    away.away.enabled = true
    away.away.content = {
      ...emptyAutoContentDraft(), mode: 'commerce',
      commerce: { ...emptyCommerceDraft(), header: 'عروضنا', body: 'اختر ما يناسبك', sections: [{ title: 'منتجات', ids: ['wv-1', 'wv-2'] }] },
    }
    expect(automationBlockWrite(away, 'away', 'tiktok')).toBeNull()
    // The same draft stays valid on WhatsApp, which carries the catalog.
    expect(automationBlockWrite(away, 'away', 'whatsapp')).not.toBeNull()
  })
})

describe('channel automation draft', () => {
  const automation = {
    welcome: { enabled: true, idle_days: 0, content: { body: 'أهلًا' } },
    away: { enabled: false, repeat_hours: 12, content: null },
    csat: { enabled: false, question: 'كيف تقيّم خدمتنا؟', good: 'راضٍ', neutral: 'محايد', bad: 'غير راضٍ' },
  }
  const BLOCKS = ['welcome', 'away', 'csat'] as const

  it('gives each stored block back unchanged, on its own', () => {
    for (const block of BLOCKS) expect(automationBlockWrite(automationToDraft(automation), block)).toEqual({ [block]: automation[block] })
  })

  it('refuses an enabled message without content, and a survey without a label, each in its own block', () => {
    const draft = automationToDraft(automation)
    draft.away.enabled = true
    expect(automationBlockWrite(draft, 'away')).toBeNull()
    expect(automationBlockWrite(draft, 'welcome')).not.toBeNull()
    draft.csat.bad = ''
    expect(automationBlockWrite(draft, 'csat')).toBeNull()
  })
})

describe('the week in words', () => {
  it('joins the days that follow each other with the same ranges, from Sunday, and leaves closed days out', () => {
    const day = (weekday: number, from = '09:00', to = '17:00') => ({ weekday, from, to })
    expect(weekSummary({ timezone: 'UTC', holidays: [], days: [day(0), day(6), day(1, '10:00'), day(3, '10:00'), day(4, '13:00'), day(4, '08:00', '12:00')] })).toEqual([
      { from: 6, to: 0, ranges: ['09:00–17:00'] },
      { from: 1, to: 1, ranges: ['10:00–17:00'] },
      { from: 3, to: 3, ranges: ['10:00–17:00'] },
      { from: 4, to: 4, ranges: ['08:00–12:00', '13:00–17:00'] },
    ])
  })
})

describe('rule draft', () => {
  const rule: InboxRule = {
    id: 4, company_id: 1, sequence: 10, channel: { id: 1, name: 'واتساب' }, flow: null, name: 'حجز', active: true, match_kind: 'contains', keywords: ['حجز'], option_id: null,
    flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true,
    reply: { body: 'تفضل' }, resolve: false, department: { id: 2, name: 'المبيعات' }, assignee: null, tags: [{ id: 1, name: 'حجز' }], priority: 'high',
  }

  it('turns a stored rule into the write body it came from', () => {
    expect(ruleWrite(ruleToDraft(rule))).toEqual({
      channel_id: 1, flow_id: null, flow_field_key: null, flow_answer_value: null, name: 'حجز', active: true, match_kind: 'contains', keywords: ['حجز'], option_id: null, hours: 'any', stop: true,
      reply: { body: 'تفضل' }, resolve: false, department_id: 2, assignee_id: null, tag_ids: [1], priority: 'high',
    })
  })

  it('needs a keyword for a text match, an option id for an option match, and an action', () => {
    const draft = ruleToDraft(rule)
    draft.keywords = []
    expect(ruleWrite(draft)).toBeNull()
    draft.matchKind = 'option'
    expect(ruleWrite(draft)).toBeNull()
    draft.optionId = 'btn_1'
    expect(ruleWrite(draft)?.option_id).toBe('btn_1')
    const bare = { ...emptyRuleDraft(), name: 'x', matchKind: 'any' as const, replyEnabled: false }
    expect(ruleWrite(bare)).toBeNull()
    expect(ruleWrite({ ...bare, resolve: true })).not.toBeNull()
  })

  it('rejects a draft whose reply is switched on but cannot be built, and sends reply null only when it is off', () => {
    const draft = ruleToDraft(rule)
    draft.reply = emptyRuleDraft().reply
    expect(draft.replyEnabled).toBe(true)
    expect(ruleWrite(draft)).toBeNull()
    expect(ruleWrite({ ...draft, replyEnabled: false })).toMatchObject({ reply: null })
  })

  it('sends keywords only for a text match and an option id only for an option match', () => {
    const draft = { ...ruleToDraft(rule), matchKind: 'any' as const, optionId: 'btn_1' }
    expect(ruleWriteCandidate(draft)).toMatchObject({ keywords: [], option_id: null })
    expect(ruleWrite(draft)).not.toBeNull()
  })

  it('sends a form id and optional field/answer condition only for a form match and reads them back from a stored rule', () => {
    const draft = { ...ruleToDraft({ ...rule, match_kind: 'flow', keywords: [], flow: { id: 6, name: 'طلب موعد' }, flow_field_key: 'service', flow_answer_value: 'o1' }) }
    expect(draft.flowId).toBe(6)
    expect(draft.flowFieldKey).toBe('service')
    expect(draft.flowAnswerValue).toBe('o1')
    expect(ruleWrite(draft)).toMatchObject({ match_kind: 'flow', flow_id: 6, flow_field_key: 'service', flow_answer_value: 'o1', keywords: [], option_id: null })
    expect(ruleWrite({ ...draft, flowAnswerValue: '   ' })).toBeNull()
    expect(ruleWrite({ ...draft, flowFieldKey: null, flowAnswerValue: 'o1' })).toMatchObject({ flow_field_key: null, flow_answer_value: null })
    expect(ruleWrite({ ...draft, flowId: null })).toBeNull()
    expect(ruleWriteCandidate({ ...draft, matchKind: 'any' })).toMatchObject({ flow_id: null, flow_field_key: null, flow_answer_value: null })
  })

  const flow: Pick<InboxFlow, 'screens'> = {
    screens: [
      {
        id: 1, key: 'SCREEN_A', title: 'تفاصيل', footer_label: 'إرسال',
        fields: [
          { id: 1, kind: 'heading', text: 'مرحبًا' },
          { id: 2, kind: 'dropdown', key: 'service', label: 'نوع الخدمة', required: true, sensitive: false, options: [{ key: 'o1', title: 'كشف', description: null }] },
          { id: 3, kind: 'opt_in', key: 'consent', label: 'موافقة التواصل', required: false },
          { id: 4, kind: 'text_input', key: 'city', label: 'المدينة', required: false, sensitive: false, input_type: 'text', helper_text: null, min_chars: null, max_chars: null },
        ],
      },
    ],
  }

  it('lists the fields of a form that take an answer', () => {
    expect(flowInputFields(null)).toEqual([])
    expect(flowInputFields(flow).map(field => field.key)).toEqual(['service', 'consent', 'city'])
  })

  it('says in one line what a rule waits for, the asked form answer included', () => {
    const t = (key: string) => ({
      'inbox.automation.rules.flowOptInYes': 'نعم', 'inbox.automation.rules.flowOptInNo': 'لا', 'app.listSeparator': '، ',
    }[key] ?? key.replace('inbox.automation.rules.match.', ''))
    const asks = (extra: Partial<InboxRule>, screens: typeof flow | null = flow) => ruleCondition({
      match_kind: 'any', keywords: [], option_id: null, flow: null, flow_field_key: null, flow_answer_value: null, ...extra,
    }, t, screens)
    const form = { match_kind: 'flow', flow: { id: 6, name: 'طلب موعد' } } as const
    expect(asks({})).toBe('any')
    expect(asks({ match_kind: 'contains', keywords: ['سعر', 'كم'] })).toBe('contains: سعر، كم')
    expect(asks({ match_kind: 'option', option_id: 'btn_1' })).toBe('option: btn_1')
    expect(asks(form)).toBe('flow: طلب موعد')
    expect(asks({ ...form, flow_field_key: 'service', flow_answer_value: 'o1' })).toBe('flow: طلب موعد، نوع الخدمة: كشف')
    expect(asks({ ...form, flow_field_key: 'consent', flow_answer_value: 'true' })).toBe('flow: طلب موعد، موافقة التواصل: نعم')
    expect(asks({ ...form, flow_field_key: 'consent', flow_answer_value: 'false' })).toBe('flow: طلب موعد، موافقة التواصل: لا')
    expect(asks({ ...form, flow_field_key: 'city', flow_answer_value: 'الرياض' })).toBe('flow: طلب موعد، المدينة: الرياض')
    // An option that is gone, or a form that cannot be read, falls back to what is stored.
    expect(asks({ ...form, flow_field_key: 'service', flow_answer_value: 'o9' })).toBe('flow: طلب موعد، نوع الخدمة: o9')
    expect(asks({ ...form, flow_field_key: 'service', flow_answer_value: 'o1' }, null)).toBe('flow: طلب موعد، service: o1')
  })

  it('names the first thing a draft still needs and the part that has it, and nothing once the server would take it', () => {
    const draft = emptyRuleDraft()
    const asks = (message: string, part: 'when' | 'then' | null, change: Partial<typeof draft>) => {
      expect(ruleProblem(draft)).toEqual({ message, part })
      expect(ruleWrite(draft)).toBeNull()
      Object.assign(draft, change)
    }
    asks('inboxBoard.rule.nameRequired', null, { name: 'أسعار' })
    asks('inbox.automation.rules.keywordsRequired', 'when', { matchKind: 'option' })
    asks('inbox.automation.rules.optionRequired', 'when', { matchKind: 'flow' })
    asks('inbox.automation.rules.flowNeedsChannel', 'when', { channelId: 3 })
    asks('inbox.automation.rules.flowRequired', 'when', { flowId: 6, flowFieldKey: 'service' })
    asks('inbox.automation.rules.flowAnswerRequired', 'when', { flowAnswerValue: 'o1' })
    asks('inbox.automation.contentRequired', 'then', { replyEnabled: false })
    asks('inbox.automation.rules.actionRequired', 'then', { tagIds: Array.from({ length: 21 }, (_, id) => id + 1) })
    asks('inboxBoard.rule.invalid', null, { tagIds: [1] })
    expect(ruleProblem(draft)).toBeNull()
    expect(ruleWrite(draft)).not.toBeNull()
  })

  it('extracts a preview kind and body from text, interactive and commerce replies', () => {
    expect(ruleReplyPreview({ body: 'مرحبًا بك' })).toEqual({ kind: 'text', text: 'مرحبًا بك' })
    expect(ruleReplyPreview({ interactive: BUTTONS })).toEqual({ kind: 'interactive', text: 'اختر' })
    expect(ruleReplyPreview({ commerce: { type: 'product', body: 'قهوة مختصة', footer: null, product_retailer_id: 'wv-1' } })).toEqual({ kind: 'commerce', text: 'قهوة مختصة' })
    expect(ruleReplyPreview({ commerce: { type: 'product', body: null, footer: null, product_retailer_id: 'wv-1' } })).toEqual({ kind: 'commerce', text: '' })
  })
})

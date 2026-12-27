import {
  InboxAutoContentSchema, InboxChannelAutomationWriteSchema, InboxRuleWriteSchema, InboxWorkingHoursSchema,
  type InboxAutoContent, type InboxChannelAutomation, type InboxChannelAutomationWrite, type InboxChannelKind, type InboxFlow, type InboxFlowField, type InboxPriority, type InboxRule, type InboxRuleMatchKind, type InboxRuleWrite, type InboxWorkingHours,
} from '@liwan/contracts'
import { buildCommerceContent, commerceToDraft, emptyCommerceDraft, type CommerceDraft } from './inboxCommerce'
import { TIKTOK_INTERACTIVE_LIMITS, buildInteractive, emptyInteractiveDraft, interactiveToDraft, type InteractiveDraft } from './inboxInteractive'

// Pure helpers of the inbox automation screens: the weekly hours grid, the text-or-interactive content of an
// automatic message, and a rule form. Each editor works on a draft; the contract schemas decide what may be saved.
// A TikTok channel narrows the content to what TikTok carries (D3, D10): its welcome is a text of up to 250 characters
// it pushes itself, and every other automatic message is a text or a button card.

/** The longest TikTok welcome text: TikTok's own WELCOME_MESSAGE limit, which LiwanOS pushes rather than sends. */
export const TIKTOK_WELCOME_MAX = 250
/** TikTok's survey goes out as a button card, so its question is that card's title (40 characters). */
export const TIKTOK_SURVEY_QUESTION_MAX = TIKTOK_INTERACTIVE_LIMITS.body
export const TWILIO_TEXT_MAX = 1600

export interface TwilioAutoContentOptions {
  hasMeta: boolean
}


// ---------------------------------------------------------------- working hours

/** Odoo's weekday numbers (0 = Monday ... 6 = Sunday), in the order the week is shown: Sunday first. */
export const WEEK_ORDER: readonly number[] = [6, 0, 1, 2, 3, 4, 5]
export const DEFAULT_TIMEZONE = 'Asia/Riyadh'
export const DEFAULT_RANGE = { from: '09:00', to: '17:00' } as const
const TIMEZONES = [
  'Asia/Riyadh', 'Asia/Dubai', 'Asia/Kuwait', 'Asia/Qatar', 'Asia/Bahrain', 'Asia/Muscat', 'Asia/Baghdad', 'Asia/Amman',
  'Africa/Cairo', 'Europe/Istanbul', 'Europe/London', 'UTC',
] as const

export interface HoursRangeDraft { from: string; to: string }
export interface HolidayDraft { name: string; date_from: string; date_to: string }
export interface HoursDraft {
  timezone: string
  /** Index = weekday; each day holds its ranges (none = closed). */
  week: HoursRangeDraft[][]
  holidays: HolidayDraft[]
}

export const emptyHoursDraft = (): HoursDraft => ({ timezone: DEFAULT_TIMEZONE, week: Array.from({ length: 7 }, () => []), holidays: [] })

export function hoursToDraft(hours: InboxWorkingHours): HoursDraft {
  const draft = emptyHoursDraft()
  draft.timezone = hours.timezone
  for (const range of hours.days) draft.week[range.weekday]!.push({ from: range.from, to: range.to })
  for (const day of draft.week) day.sort((a, b) => a.from.localeCompare(b.from))
  draft.holidays = hours.holidays.map(holiday => ({ ...holiday }))
  return draft
}

export function draftToHours(draft: HoursDraft): InboxWorkingHours {
  return {
    timezone: draft.timezone,
    days: draft.week.flatMap((ranges, weekday) => ranges.map(range => ({ weekday, from: range.from, to: range.to }))),
    holidays: draft.holidays.map(holiday => ({ name: holiday.name.trim(), date_from: holiday.date_from, date_to: holiday.date_to })),
  }
}

/** The weekdays whose ranges overlap each other (the contract checks one range at a time, not a day). */
export function overlappingWeekdays(draft: HoursDraft): number[] {
  return draft.week.flatMap((ranges, weekday) => {
    const sorted = [...ranges].sort((a, b) => a.from.localeCompare(b.from))
    return sorted.some((range, index) => index > 0 && range.from < sorted[index - 1]!.to) ? [weekday] : []
  })
}

export const hoursValid = (draft: HoursDraft) => InboxWorkingHoursSchema.safeParse(draftToHours(draft)).success && !overlappingWeekdays(draft).length

/** Timezones offered in the select; the saved one is kept even when it is not in the short list. */
export function timezoneChoices(current: string): string[] {
  return TIMEZONES.includes(current as typeof TIMEZONES[number]) ? [...TIMEZONES] : [current, ...TIMEZONES]
}

// ---------------------------------------------------------------- automatic message content

export type AutoContentMode = 'text' | 'interactive' | 'commerce'
export interface AutoContentDraft { mode: AutoContentMode; body: string; interactive: InteractiveDraft; commerce: CommerceDraft }

export const emptyAutoContentDraft = (): AutoContentDraft => ({ mode: 'text', body: '', interactive: emptyInteractiveDraft(), commerce: emptyCommerceDraft() })

export function autoContentToDraft(content: InboxAutoContent | null): AutoContentDraft {
  const draft = emptyAutoContentDraft()
  if (!content) return draft
  if ('interactive' in content) return { ...draft, mode: 'interactive', interactive: interactiveToDraft(content.interactive) }
  if ('commerce' in content) return { ...draft, mode: 'commerce', commerce: commerceToDraft(content.commerce) }
  return { ...draft, body: content.body }
}

/** The content the server stores, or null while the draft is empty or breaks a limit. */
export function buildAutoContent(draft: AutoContentDraft, kind: InboxChannelKind = 'whatsapp', twilio?: TwilioAutoContentOptions): InboxAutoContent | null {
  const body = draft.body.trim()
  if (twilio && draft.mode === 'text' && Array.from(body).length > TWILIO_TEXT_MAX) return null
  if (twilio && draft.mode === 'interactive') {
    const { header, footer, type, sections } = draft.interactive
    if (header.trim() || footer.trim() || (type === 'list' && sections.some(section => section.title.trim()))) return null
    if (type === 'flow' && !twilio.hasMeta) return null
  }
  if (twilio && draft.mode === 'commerce' && !twilio.hasMeta) return null

  const candidate = draft.mode === 'text'
    ? { body }
    : draft.mode === 'interactive'
      ? { interactive: buildInteractive(draft.interactive, kind, !!twilio) }
      : { commerce: buildCommerceContent(draft.commerce, !!twilio) }
  const parsed = InboxAutoContentSchema.safeParse(candidate)
  return parsed.success ? parsed.data : null
}

/** One automatic message's content: TikTok's welcome is its plain text only and TikTok carries no products in an
 * automatic message (its away message is a text or a button card); every other message follows the channel. */
function autoMessageContent(content: AutoContentDraft, kind: InboxChannelKind, welcome: boolean, twilio?: TwilioAutoContentOptions): InboxAutoContent | null {
  if (kind === 'tiktok') {
    if (welcome) {
      const body = content.mode === 'text' ? content.body.trim() : ''
      return body && body.length <= TIKTOK_WELCOME_MAX ? { body } : null
    }
    if (content.mode === 'commerce') return null
  }
  return buildAutoContent(content, kind, twilio)
}

// ---------------------------------------------------------------- rules

type InboxRuleHours = InboxRule['hours']
export const RULE_MATCH_KINDS: readonly InboxRuleMatchKind[] = ['any', 'contains', 'exact', 'starts_with', 'option', 'flow', 'order']
/** The matches a channel kind can produce: a submitted form and a cart come from WhatsApp alone. */
export const ruleMatchKinds = (kind: InboxChannelKind): readonly InboxRuleMatchKind[] =>
  kind === 'tiktok' ? RULE_MATCH_KINDS.filter(match => match !== 'flow' && match !== 'order') : RULE_MATCH_KINDS
export const RULE_HOURS: readonly InboxRuleHours[] = ['any', 'inside', 'outside']
export const TEXT_MATCH_KINDS: readonly InboxRuleMatchKind[] = ['contains', 'exact', 'starts_with']

export interface RuleDraft {
  name: string
  active: boolean
  channelId: number | null
  matchKind: InboxRuleMatchKind
  keywords: string[]
  optionId: string
  /** The form whose submission triggers the rule, for the `flow` match. */
  flowId: number | null
  /** Optional form field key whose answer must match `flowAnswerValue`, for the `flow` match. */
  flowFieldKey: string | null
  /** Expected answer value (choice key, 'true'/'false', ISO date, or text) when `flowFieldKey` is set. */
  flowAnswerValue: string
  hours: InboxRuleHours
  stop: boolean
  replyEnabled: boolean
  reply: AutoContentDraft
  departmentId: number | null
  assigneeId: number | null
  tagIds: number[]
  priority: InboxPriority | null
  resolve: boolean
}

export const emptyRuleDraft = (): RuleDraft => ({
  name: '', active: true, channelId: null, matchKind: 'contains', keywords: [], optionId: '', flowId: null, flowFieldKey: null, flowAnswerValue: '', hours: 'any', stop: true,
  replyEnabled: true, reply: emptyAutoContentDraft(), departmentId: null, assigneeId: null, tagIds: [], priority: null, resolve: false,
})

export function ruleToDraft(rule: InboxRule): RuleDraft {
  return {
    name: rule.name, active: rule.active, channelId: rule.channel?.id ?? null, matchKind: rule.match_kind, keywords: [...rule.keywords],
    optionId: rule.option_id ?? '', flowId: rule.flow?.id ?? null, flowFieldKey: rule.flow_field_key, flowAnswerValue: rule.flow_answer_value ?? '',
    hours: rule.hours, stop: rule.stop, replyEnabled: rule.reply !== null, reply: autoContentToDraft(rule.reply),
    departmentId: rule.department?.id ?? null, assigneeId: rule.assignee?.id ?? null, tagIds: rule.tags.map(tag => tag.id), priority: rule.priority, resolve: rule.resolve,
  }
}

/** Drops from a rule draft what its channel kind does not carry: a TikTok rule has no form or cart match and no product reply. */
export function fitRuleDraft(draft: RuleDraft, kind: InboxChannelKind): void {
  if (!ruleMatchKinds(kind).includes(draft.matchKind)) draft.matchKind = 'contains'
  if (kind === 'tiktok' && draft.reply.mode === 'commerce') draft.reply.mode = 'text'
}

/** The write body for a draft: keywords only for a text match, the option id only for an option match, and a form (with optional field/answer pair) only for a flow match. */
export function ruleWriteCandidate(draft: RuleDraft, twilio?: TwilioAutoContentOptions, kind: InboxChannelKind = 'whatsapp'): Record<keyof InboxRuleWrite, unknown> {
  const text = TEXT_MATCH_KINDS.includes(draft.matchKind)
  const isFlow = draft.matchKind === 'flow'
  const flowFieldKey = isFlow && draft.flowFieldKey ? draft.flowFieldKey : null
  const flowAnswerValue = flowFieldKey ? draft.flowAnswerValue.trim() || null : null
  return {
    name: draft.name.trim(), active: draft.active, channel_id: draft.channelId, match_kind: draft.matchKind,
    keywords: text ? draft.keywords.map(word => word.trim()).filter(Boolean) : [],
    option_id: draft.matchKind === 'option' ? draft.optionId.trim() || null : null,
    flow_id: isFlow ? draft.flowId : null,
    flow_field_key: flowFieldKey,
    flow_answer_value: flowAnswerValue,
    hours: draft.hours, stop: draft.stop,
    reply: draft.replyEnabled ? buildAutoContent(draft.reply, kind, draft.active ? twilio : undefined) : null,
    resolve: draft.resolve, department_id: draft.departmentId, assignee_id: draft.assigneeId, tag_ids: draft.tagIds, priority: draft.priority,
  }
}

export type InboxFlowInputField = Extract<InboxFlowField, { key: string }>

/** All fields of a form that collect an answer (those carrying a `key`). */
export function flowInputFields(flow: Pick<InboxFlow, 'screens'> | null | undefined): InboxFlowInputField[] {
  if (!flow) return []
  return flow.screens.flatMap(screen => screen.fields).filter((field): field is InboxFlowInputField => 'key' in field)
}

/** Human-readable field and answer labels for a form rule's optional answer condition, falling back to stored keys. */
export function formatFlowRuleCondition(
  rule: Pick<InboxRule, 'flow_field_key' | 'flow_answer_value'>,
  flow: Pick<InboxFlow, 'screens'> | null | undefined,
  t: (key: string) => string,
): { fieldLabel: string; answerLabel: string } | null {
  if (!rule.flow_field_key || !rule.flow_answer_value) return null
  const field = flowInputFields(flow).find(item => item.key === rule.flow_field_key)
  const fieldLabel = field?.label ?? rule.flow_field_key
  let answerLabel = rule.flow_answer_value
  if (field && 'options' in field) {
    answerLabel = field.options.find(opt => opt.key === rule.flow_answer_value)?.title ?? rule.flow_answer_value
  } else if (field?.kind === 'opt_in') {
    if (rule.flow_answer_value === 'true') answerLabel = t('inbox.automation.rules.flowOptInYes')
    else if (rule.flow_answer_value === 'false') answerLabel = t('inbox.automation.rules.flowOptInNo')
  }
  return { fieldLabel, answerLabel }
}

/** The write body, or null while the draft is incomplete; a reply that is switched on but cannot be built is never sent as "no reply". */
export function ruleWrite(draft: RuleDraft, twilio?: TwilioAutoContentOptions, kind: InboxChannelKind = 'whatsapp'): InboxRuleWrite | null {
  const candidate = ruleWriteCandidate(draft, twilio, kind)
  if (draft.replyEnabled && candidate.reply === null) return null
  const parsed = InboxRuleWriteSchema.safeParse(candidate)
  return parsed.success ? parsed.data : null
}

/** Short readable preview of a rule's reply content for the visual flowchart. */
export function ruleReplyPreview(content: InboxAutoContent): { kind: AutoContentMode; text: string } {
  if ('interactive' in content) return { kind: 'interactive', text: content.interactive.body }
  if ('commerce' in content) return { kind: 'commerce', text: content.commerce.body ?? '' }
  return { kind: 'text', text: content.body }
}

/** The order after moving one rule a step; the same list when it is already at that end. */
export function moveRuleId(ids: readonly number[], id: number, step: -1 | 1): number[] {
  const from = ids.indexOf(id)
  const to = from + step
  if (from < 0 || to < 0 || to >= ids.length) return [...ids]
  const next = [...ids]
  next.splice(to, 0, next.splice(from, 1)[0]!)
  return next
}

// ---------------------------------------------------------------- channel automatic messages

export interface ChannelAutomationDraft {
  welcome: { enabled: boolean; idleDays: number; content: AutoContentDraft }
  away: { enabled: boolean; repeatHours: number; content: AutoContentDraft }
  csat: { enabled: boolean; question: string; good: string; neutral: string; bad: string }
}

export function automationToDraft(automation: InboxChannelAutomation): ChannelAutomationDraft {
  return {
    welcome: { enabled: automation.welcome.enabled, idleDays: automation.welcome.idle_days, content: autoContentToDraft(automation.welcome.content) },
    away: { enabled: automation.away.enabled, repeatHours: automation.away.repeat_hours, content: autoContentToDraft(automation.away.content) },
    csat: { ...automation.csat },
  }
}

/** The body the server stores; a disabled message with an unfinished draft is saved without content. */
export function automationCandidate(draft: ChannelAutomationDraft, kind: InboxChannelKind = 'whatsapp', twilio?: TwilioAutoContentOptions) {
  return {
    welcome: { enabled: draft.welcome.enabled, idle_days: draft.welcome.idleDays, content: autoMessageContent(draft.welcome.content, kind, true, draft.welcome.enabled ? twilio : undefined) },
    away: { enabled: draft.away.enabled, repeat_hours: draft.away.repeatHours, content: autoMessageContent(draft.away.content, kind, false, draft.away.enabled ? twilio : undefined) },
    csat: { enabled: draft.csat.enabled, question: draft.csat.question.trim(), good: draft.csat.good.trim(), neutral: draft.csat.neutral.trim(), bad: draft.csat.bad.trim() },
  }
}

export function automationWrite(draft: ChannelAutomationDraft, kind: InboxChannelKind = 'whatsapp', twilio?: TwilioAutoContentOptions): InboxChannelAutomationWrite | null {
  const parsed = InboxChannelAutomationWriteSchema.safeParse(automationCandidate(draft, kind, twilio))
  return parsed.success ? parsed.data : null
}

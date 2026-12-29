import {
  InboxAutoContentSchema, InboxChannelAutomationWriteSchema, InboxRuleWriteSchema, InboxWorkingHoursSchema,
  type InboxAutoContent, type InboxChannelAutomation, type InboxChannelAutomationWrite, type InboxChannelKind, type InboxFlow, type InboxFlowField, type InboxPriority, type InboxRule, type InboxRuleMatchKind, type InboxRuleWrite, type InboxWorkingHours,
} from '@liwan/contracts'
import { joinList } from '../../utils/listFormat'
import { buildCommerceContent, commerceToDraft, emptyCommerceDraft, type CommerceDraft } from './inboxCommerce'
import { TIKTOK_INTERACTIVE_LIMITS, buildInteractive, emptyInteractiveDraft, interactiveToDraft, type InteractiveDraft } from './inboxInteractive'

// Pure helpers of the inbox automation screens: the weekly hours grid, the text-or-interactive content of an
// automatic message, and a rule form. Each editor works on a draft; the contract schemas decide what may be saved.
// A TikTok channel narrows the content to what TikTok carries (D3, D10): its welcome is a text of up to 250 characters
// it shows itself, and every other automatic message is a text or a button card.

/** The longest TikTok welcome text: TikTok's own WELCOME_MESSAGE limit. */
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

/** Days that follow each other with the same ranges, in the order the week is shown; a closed day is left out. */
export function weekSummary(hours: InboxWorkingHours): { from: number; to: number; ranges: string[] }[] {
  const { week } = hoursToDraft(hours)
  const groups: { from: number; to: number; ranges: string[] }[] = []
  let open: typeof groups[number] | undefined
  for (const weekday of WEEK_ORDER) {
    const ranges = week[weekday]!.map(range => `${range.from}–${range.to}`)
    if (!ranges.length) open = undefined
    else if (open && open.ranges.join() === ranges.join()) open.to = weekday
    else groups.push(open = { from: weekday, to: weekday, ranges })
  }
  return groups
}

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
 * automatic message; every other message follows the channel. */
function autoMessageContent(content: AutoContentDraft, kind: InboxChannelKind, welcome: boolean, twilio?: TwilioAutoContentOptions): InboxAutoContent | null {
  if (kind === 'tiktok' && welcome) {
    const body = content.mode === 'text' ? content.body.trim() : ''
    return body && body.length <= TIKTOK_WELCOME_MAX ? { body } : null
  }
  return kind === 'tiktok' && content.mode === 'commerce' ? null : buildAutoContent(content, kind, twilio)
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

type FlowScreens = Pick<InboxFlow, 'screens'> | null | undefined

/** The form answer a rule asks for, as "field: answer"; the stored keys stand in for labels that cannot be read. */
function flowAnswerCondition(rule: Pick<InboxRule, 'flow_field_key' | 'flow_answer_value'>, t: (key: string) => string, flow: FlowScreens): string | null {
  const answer = rule.flow_answer_value
  if (!rule.flow_field_key || !answer) return null
  const field = flowInputFields(flow).find(item => item.key === rule.flow_field_key)
  let label = answer
  if (field && 'options' in field) label = field.options.find(option => option.key === answer)?.title ?? answer
  else if (field?.kind === 'opt_in') label = t(`inbox.automation.rules.${answer === 'true' ? 'flowOptInYes' : 'flowOptInNo'}`)
  return `${field?.label ?? rule.flow_field_key}: ${label}`
}

/** What a rule waits for, in one line. `flow` is the form of a form rule, for the names of the field and the answer it asks for. */
export function ruleCondition(
  rule: Pick<InboxRule, 'match_kind' | 'keywords' | 'option_id' | 'flow' | 'flow_field_key' | 'flow_answer_value'>,
  t: (key: string) => string,
  flow?: FlowScreens,
): string {
  const match = t(`inbox.automation.rules.match.${rule.match_kind}`)
  const wanted = [...rule.keywords, rule.option_id, rule.flow?.name, flowAnswerCondition(rule, t, flow)].filter(part => part != null)
  return wanted.length ? `${match}: ${joinList(wanted, t)}` : match
}

/** The write body, or null while the draft is incomplete; a reply that is switched on but cannot be built is never sent as "no reply". */
export function ruleWrite(draft: RuleDraft, twilio?: TwilioAutoContentOptions, kind: InboxChannelKind = 'whatsapp'): InboxRuleWrite | null {
  const candidate = ruleWriteCandidate(draft, twilio, kind)
  if (draft.replyEnabled && candidate.reply === null) return null
  const parsed = InboxRuleWriteSchema.safeParse(candidate)
  return parsed.success ? parsed.data : null
}

export interface RuleProblem {
  /** Its message key. */
  message: string
  /** The part of the rule that has it; null for the name and the channel, or when the contract refuses the rule without saying where. */
  part: 'when' | 'then' | null
}

/** The first thing a draft still needs before the server takes it; null when it can be saved. */
export function ruleProblem(draft: RuleDraft, twilio?: TwilioAutoContentOptions, kind: InboxChannelKind = 'whatsapp'): RuleProblem | null {
  const write = ruleWriteCandidate(draft, twilio, kind) as InboxRuleWrite
  const when = (message: string): RuleProblem => ({ message: `inbox.automation.rules.${message}`, part: 'when' })
  const acts = draft.replyEnabled || write.department_id !== null || write.assignee_id !== null || write.tag_ids.length > 0 || write.priority !== null || write.resolve
  if (!write.name) return { message: 'inboxBoard.rule.nameRequired', part: null }
  if (TEXT_MATCH_KINDS.includes(write.match_kind) && !write.keywords.length) return when('keywordsRequired')
  if (write.match_kind === 'option' && !write.option_id) return when('optionRequired')
  // The channel is picked above the parts, so no part of the rule can fix its absence.
  if (write.match_kind === 'flow' && write.channel_id === null) return { message: 'inbox.automation.rules.flowNeedsChannel', part: null }
  if (write.match_kind === 'flow' && write.flow_id === null) return when('flowRequired')
  if (write.flow_field_key && !write.flow_answer_value) return when('flowAnswerRequired')
  if (!acts) return { message: 'inbox.automation.rules.actionRequired', part: 'then' }
  if (draft.replyEnabled && !write.reply) return { message: 'inbox.automation.contentRequired', part: 'then' }
  return ruleWrite(draft, twilio, kind) ? null : { message: 'inboxBoard.rule.invalid', part: null }
}

/** What a rule replies with, short enough for its step on the board. */
export function ruleReplyPreview(content: InboxAutoContent): { kind: AutoContentMode; text: string } {
  if ('interactive' in content) return { kind: 'interactive', text: content.interactive.body }
  if ('commerce' in content) return { kind: 'commerce', text: content.commerce.body ?? '' }
  return { kind: 'text', text: content.body }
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

export type AutomationBlock = keyof ChannelAutomationDraft

/**
 * The body that saves one block of a channel's automatic messages, or null while the server would refuse it. A disabled
 * message with an unfinished draft is saved without content.
 */
export function automationBlockWrite(draft: ChannelAutomationDraft, block: AutomationBlock, kind: InboxChannelKind = 'whatsapp', twilio?: TwilioAutoContentOptions): Partial<InboxChannelAutomationWrite> | null {
  const message = (name: 'welcome' | 'away') => ({
    enabled: draft[name].enabled, content: autoMessageContent(draft[name].content, kind, name === 'welcome', draft[name].enabled ? twilio : undefined),
  })
  const value = block === 'csat'
    ? { enabled: draft.csat.enabled, question: draft.csat.question.trim(), good: draft.csat.good.trim(), neutral: draft.csat.neutral.trim(), bad: draft.csat.bad.trim() }
    : { ...message(block), ...(block === 'welcome' ? { idle_days: draft.welcome.idleDays } : { repeat_hours: draft.away.repeatHours }) }
  if ('content' in value && value.enabled && !value.content) return null
  const parsed = InboxChannelAutomationWriteSchema.shape[block].safeParse(value)
  return parsed.success ? { [block]: parsed.data } : null
}

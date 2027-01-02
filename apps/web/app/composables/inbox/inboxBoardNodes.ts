import type { InboxChannelWork, InboxRule } from '@liwan/contracts'
import type { FlowBoardEdge, FlowBoardNode } from '@liwan/ui/app/utils/flowBoard'
import { INBOX_COMPANY_HOURS_FEATURES } from '../../modules/inbox/companyHours'
import { moduleOpen, type FeatureAccess } from '../../modules/registry'
import { queryText } from '../../utils/routeQuery'
import { parsePositiveId } from '../../utils/routeParams'
import { ruleCondition } from './inboxAutomation'
import { isSharedBox } from './inboxFeatures'

/*
 * The one list of the steps on the auto-reply board. A step is a unit: what is dragged as one, under an id that is also
 * its layout key (a rule group is stored by its rule). A unit opens one or more stops, the values of `?node=`.
 *
 * A step follows the module that owns it. One whose module is switched off is not drawn; a tenant that can only read keeps
 * its modules, so it sees the same steps and changes none (as `useInboxModuleOff` has it). The server gates every route.
 */

/** `team`: the team its conversations start with; not said by the channel list of a campaigns manager. */
export type InboxBoardChannel = Pick<InboxChannelWork, 'id' | 'name' | 'kind'> & Partial<Pick<InboxChannelWork, 'team'>>

export interface InboxBoardContext {
  t: (key: string, values?: Record<string, unknown>) => string
  /** Whether the tenant holds a feature, for reading or for writing. */
  features: FeatureAccess
  /** Whether the user holds a capability, whatever its feature. */
  can: (capability: string) => boolean
  /** Whether a record belongs to the company the session works in: a parent also reads those of its branches, whose journey is not the one drawn. */
  ownCompany: (companyId: number) => boolean
  channel: InboxBoardChannel | null
  teams: readonly { id: number }[]
  /** In evaluation order, the ones of other channels and of branches included. */
  rules: readonly InboxRule[]
  /** A demo tenant: what lived on a settings page before stays closed to change, as every settings page does. */
  demo: boolean
  /** The rule a new one is drafted after, null for the first place; undefined while no draft is open. */
  draftAfter: number | null | undefined
}

/** `readonly`: the user reads the settings and changes none. `locked`: the user may not read them, so nothing opens. */
type InboxBoardState = 'open' | 'readonly' | 'locked'

export interface InboxBoardUnit extends FlowBoardNode {
  icon: string
  /** What the step does or when it runs, in words. */
  condition: string
  state: InboxBoardState
  /** What it opens; the first one stands for the whole unit. */
  stops: readonly string[]
  /** Parts that are drawn but may not be read by this user. */
  lockedStops: readonly string[]
  /** Names its content in `components/inbox/board/nodes` and, unless a stop has its own, its panel in `panels`. */
  component: string
}

const AUTOMATION = 'inbox.automation.manage'
const SETTINGS = 'inbox.settings.manage'
const CHANNELS = 'inbox.channels.manage'
/** The stop of a rule that is not saved yet. */
export const DRAFT_STOP = 'new'
/** The stop of a team that is not saved yet. */
export const NEW_TEAM_STOP = 'team-new'
/** The parts of a rule group, in the order they are drawn. */
export const RULE_PARTS = ['when', 'then', 'after'] as const

export type InboxBoardGate = Pick<InboxBoardContext, 'features' | 'can' | 'ownCompany'>

export const inboxModuleOpen = (features: FeatureAccess, key: string) => moduleOpen(features, key, 'inbox.enabled')

function stateOf(ctx: Pick<InboxBoardGate, 'features'>, readable: boolean, modules: readonly string[] = ['inbox.enabled']): InboxBoardState {
  if (!readable) return 'locked'
  return ctx.features('inbox.enabled', true) && modules.some(key => ctx.features(key, true)) ? 'open' : 'readonly'
}

/**
 * A step that was edited on a settings page, which a demo tenant may not change (`demoPageRestricted`): it reads the
 * panel, and still moves the step, for a place is no setting.
 */
function settingsStep(ctx: Pick<InboxBoardContext, 'demo'>, state: InboxBoardState): Pick<InboxBoardUnit, 'state' | 'fixed'> {
  return { state: ctx.demo && state === 'open' ? 'readonly' : state, fixed: state !== 'open' }
}

const ruleState = (ctx: InboxBoardGate) => stateOf(ctx, ctx.can(AUTOMATION), ['inbox.automation'])

/** Who may read each channel list: a capability counts while its module is readable, as the server scopes the lists. */
const CHANNEL_LISTS = {
  work: [
    ['inbox.conversations.read', 'inbox.enabled'], ['inbox.templates.manage', 'inbox.whatsapp'], ['inbox.flows.manage', 'inbox.flows'],
    [AUTOMATION, 'inbox.automation'], ['inbox.catalog.manage', 'inbox.catalog'],
  ],
  channels: [[CHANNELS, 'inbox.enabled']],
  automation: [['inbox.campaigns.manage', 'inbox.campaigns']],
} as const

/** The first channel list this user may read; null when there is none, and then no channel step is drawn. */
export function boardChannelSource(ctx: InboxBoardGate): keyof typeof CHANNEL_LISTS | null {
  const readable = (list: keyof typeof CHANNEL_LISTS) => CHANNEL_LISTS[list].some(([capability, feature]) => ctx.can(capability) && ctx.features(feature))
  return (['work', 'channels', 'automation'] as const).find(readable) ?? null
}

/** Whether the server names the members of a team to this user; a channel manager only gets its name. */
export const readsTeamMembers = ({ can }: Pick<InboxBoardGate, 'can'>) => ['inbox.conversations.read', SETTINGS, AUTOMATION].some(can)

export const teamStop = (teamId: number) => `team-${teamId}`
/** Null for a new team. */
export const teamIdOfStop = (stop: string) => parsePositiveId(stop.slice('team-'.length))
export const ruleUnitId = (ruleId: number) => `rule-${ruleId}`
export const ruleIdOfUnit = (unitId: string) => (unitId.startsWith('rule-') ? parsePositiveId(unitId.slice('rule-'.length)) : null)

/** The rules of the working company that the picked channel meets: its own and those of every channel. */
export const rulesOfChannel = ({ ownCompany }: Pick<InboxBoardGate, 'ownCompany'>, rules: readonly InboxRule[], channelId: number | null) =>
  rules.filter(rule => ownCompany(rule.company_id) && (!rule.channel || rule.channel.id === channelId))

type UnitParts = Partial<InboxBoardUnit> & Pick<InboxBoardUnit, 'id' | 'icon' | 'component' | 'state'>

function unit(ctx: InboxBoardContext, parts: UnitParts): InboxBoardUnit {
  return {
    kind: parts.component.toLowerCase(),
    // A rule brings its own words.
    label: parts.label ?? ctx.t(`inboxBoard.units.${parts.id}.title`),
    condition: parts.condition ?? ctx.t(`inboxBoard.units.${parts.id}.condition`),
    fixed: parts.state !== 'open',
    lockedStops: [],
    ...parts,
    stops: parts.state === 'locked' ? [] : parts.stops ?? [parts.id],
  }
}

function hoursUnit(ctx: InboxBoardContext): InboxBoardUnit {
  const messages = !ctx.channel || !inboxModuleOpen(ctx.features, 'inbox.automation') ? []
    // TikTok shows its own welcome; LiwanOS sends none there.
    : ctx.channel.kind === 'tiktok' ? ['away'] : ['welcome', 'away']
  const readsMessages = ctx.can(AUTOMATION)
  return unit(ctx, {
    id: 'hours', icon: 'i-lucide-clock', component: 'Hours', ...settingsStep(ctx, stateOf(ctx, readsMessages || ctx.can(SETTINGS), INBOX_COMPANY_HOURS_FEATURES)),
    stops: ['hours', ...(readsMessages ? messages : [])],
    lockedStops: readsMessages ? [] : messages,
    port: ruleState(ctx) === 'open',
  })
}

/** The welcome TikTok shows is a message of automation; its questions and prompts belong to the channel. */
function tiktokUnit(ctx: InboxBoardContext): InboxBoardUnit {
  const channels = ctx.can(CHANNELS)
  const welcome = inboxModuleOpen(ctx.features, 'inbox.automation') && ctx.can(AUTOMATION)
  const modules = [...(channels ? ['inbox.tiktok'] : []), ...(welcome ? ['inbox.automation'] : [])]
  return unit(ctx, { id: 'tiktok', icon: 'i-liwan-tiktok', component: 'Tiktok', ...settingsStep(ctx, stateOf(ctx, channels || welcome, modules)) })
}

function ruleUnits(ctx: InboxBoardContext): InboxBoardUnit[] {
  const state = ruleState(ctx)
  // Without the right to read them nobody can say how many there are, only that they run here.
  if (state === 'locked') return [unit(ctx, { id: 'rules', icon: 'i-lucide-git-branch', component: 'Rules', state })]
  const manageable = state === 'open'
  const units = rulesOfChannel(ctx, ctx.rules, ctx.channel?.id ?? null).map(rule => unit(ctx, {
    id: ruleUnitId(rule.id), icon: 'i-lucide-git-branch', component: 'Rule', state,
    label: rule.name, condition: ruleCondition(rule, ctx.t), muted: !rule.active,
    stops: RULE_PARTS.map(part => `${ruleUnitId(rule.id)}.${part}`),
    port: manageable, target: manageable,
  }))
  if (manageable && ctx.draftAfter !== undefined) {
    const after = ctx.draftAfter
    // Without its rule the draft has no place and goes first, where `insertAfter` would save it.
    const place = after === null ? 0 : units.findIndex(({ id }) => id === ruleUnitId(after)) + 1
    units.splice(place, 0, unit(ctx, { id: DRAFT_STOP, icon: 'i-lucide-git-branch', component: 'Rule', state, fixed: true }))
  }
  return units
}

function generalUnit(ctx: InboxBoardContext, teams: boolean): InboxBoardUnit {
  const step = settingsStep(ctx, ctx.can(SETTINGS) ? stateOf(ctx, true) : 'readonly')
  const landing = teams ? ctx.channel?.team : null
  return unit(ctx, {
    id: 'general', icon: landing ? 'i-lucide-users' : 'i-lucide-inbox', component: 'General', ...step,
    ...(landing && { label: landing.name, condition: ctx.t('inboxBoard.general.teamCondition') }),
    stops: ['general', ...(teams ? ctx.teams.map(team => teamStop(team.id)) : []), ...(teams && step.state === 'open' ? [NEW_TEAM_STOP] : [])],
  })
}

/** The steps of the picked channel, in the order the engine runs them. */
export function boardUnits(ctx: InboxBoardContext): InboxBoardUnit[] {
  const automation = inboxModuleOpen(ctx.features, 'inbox.automation')
  const teams = inboxModuleOpen(ctx.features, 'inbox.team')
  const settings = ctx.can(SETTINGS)
  const units: InboxBoardUnit[] = []

  const start = stateOf(ctx, boardChannelSource(ctx) !== null)
  units.push(unit(ctx, { id: 'start', icon: 'i-lucide-message-square-plus', component: 'Start', ...settingsStep(ctx, start === 'open' && !ctx.can(CHANNELS) ? 'readonly' : start) }))
  if (ctx.channel?.kind === 'tiktok' && inboxModuleOpen(ctx.features, 'inbox.tiktok')) units.push(tiktokUnit(ctx))
  if (ctx.channel && inboxModuleOpen(ctx.features, 'crm.enabled')) {
    const state = stateOf(ctx, ctx.can(CHANNELS) && ctx.can('crm.settings.manage'), ['crm.enabled'])
    units.push(unit(ctx, { id: 'opportunity', icon: 'i-lucide-handshake', component: 'Opportunity', ...settingsStep(ctx, state) }))
  }
  if (INBOX_COMPANY_HOURS_FEATURES.some(key => inboxModuleOpen(ctx.features, key))) units.push(hoursUnit(ctx))
  if (automation) units.push(...ruleUnits(ctx))
  // With teams off by the policy the inbox distributes among all staff, so the step stays.
  const shared = isSharedBox(ctx.features)
  const distributes = teams || shared
  if (distributes) units.push(unit(ctx, { id: 'distribution', icon: 'i-lucide-shuffle', component: 'Distribution', ...settingsStep(ctx, stateOf(ctx, settings, [shared ? 'inbox.enabled' : 'inbox.team'])) }))
  units.push(generalUnit(ctx, teams))
  // A rule dropped on the first step after the rules becomes the last one.
  if (automation) units.find(({ id }) => id === (distributes ? 'distribution' : 'general'))!.target = ruleState(ctx) === 'open'
  if (automation) units.push(unit(ctx, { id: 'alert', icon: 'i-lucide-bell-ring', component: 'Alert', ...settingsStep(ctx, stateOf(ctx, settings, ['inbox.automation'])) }))
  units.push(unit(ctx, { id: 'autoclose', icon: 'i-lucide-archive', component: 'Autoclose', ...settingsStep(ctx, stateOf(ctx, settings)) }))
  if (automation && ctx.channel) units.push(unit(ctx, { id: 'survey', icon: 'i-lucide-smile', component: 'Survey', ...settingsStep(ctx, ruleState(ctx)) }))
  return units
}

/** One connection between each unit and the next; the ones a rule manager may add a rule on carry a plus. */
export function boardEdges(units: readonly InboxBoardUnit[], ctx: InboxBoardContext): FlowBoardEdge[] {
  const offersRule = inboxModuleOpen(ctx.features, 'inbox.automation') && ruleState(ctx) === 'open'
  const rules = new Map(ctx.rules.map(rule => [ruleUnitId(rule.id), rule]))
  return units.slice(1).map((next, index) => {
    const from = units[index]!.id
    const rule = rules.get(from)
    return {
      from, to: next.id,
      label: rule && ctx.t(rule.stop ? 'inboxBoard.edges.stop' : 'inboxBoard.edges.continue'),
      addLabel: offersRule && (rule || from === 'hours') ? ctx.t('inboxBoard.edges.addRule') : undefined,
    }
  })
}

/** The steps that show the picked channel's own settings: a link to one says nothing about another channel. */
export const CHANNEL_STOPS: readonly string[] = ['start', 'tiktok', 'opportunity', 'welcome', 'away', 'survey']

/** The unit a stop belongs to. */
export function unitOfStop(stop: string): string {
  if (stop === 'welcome' || stop === 'away') return 'hours'
  if (stop.startsWith('team-')) return 'general'
  return draftOfStop(stop)
}

/** What one unsaved draft covers: the parts of a rule share one, every other stop has its own. */
export const draftOfStop = (stop: string) => stop.split('.')[0]!

/** The panel file of a stop. */
export function panelOfStop(stop: string, owner: InboxBoardUnit): string {
  if (stop === 'welcome' || stop === 'away') return 'AutoMessage'
  return stop.startsWith('team-') ? 'Team' : owner.component
}

/** The stop a link opens and the rule a new one goes after; null for either when it is not on the board or not open to the user. */
export function parseNodeQuery(query: Readonly<Record<string, unknown>>, units: readonly InboxBoardUnit[]): { stop: string | null; after: number | null } {
  const wanted = queryText(query.node)
  const stop = wanted !== null && units.some(unit => unit.stops.includes(wanted)) ? wanted : null
  const after = parsePositiveId(query.after)
  return { stop, after: stop === DRAFT_STOP && after !== null && units.some(({ id }) => id === ruleUnitId(after)) ? after : null }
}

/** The rule a link asks to draft after; undefined unless it opens a new rule. */
export const draftAfterOf = (query: Readonly<Record<string, unknown>>) => (queryText(query.node) === DRAFT_STOP ? parsePositiveId(query.after) : undefined)

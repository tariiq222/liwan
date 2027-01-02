import { describe, expect, it } from 'vitest'
import type { InboxRule } from '@liwan/contracts'
import {
  boardChannelSource, boardEdges, boardUnits, draftOfStop, panelOfStop, parseNodeQuery, unitOfStop, type InboxBoardContext, type InboxBoardUnit,
} from '../inboxBoardNodes'
import arBoard from '../../../../i18n/locales/ar/inbox-board.json'
import arCommon from '../../../../i18n/locales/ar/common.json'
import arInbox from '../../../../i18n/locales/ar/inbox.json'
import enBoard from '../../../../i18n/locales/en/inbox-board.json'
import enCommon from '../../../../i18n/locales/en/common.json'
import enInbox from '../../../../i18n/locales/en/inbox.json'

const FEATURES = [
  'inbox.enabled', 'inbox.whatsapp', 'inbox.tiktok', 'inbox.team', 'inbox.automation', 'inbox.campaigns', 'inbox.catalog', 'inbox.flows', 'crm.enabled',
]
const MANAGE = ['inbox.automation.manage', 'inbox.settings.manage', 'inbox.channels.manage', 'crm.settings.manage']
const WHATSAPP = { id: 1, name: 'Support', kind: 'whatsapp' } as const
const TIKTOK = { id: 2, name: 'Shop', kind: 'tiktok' } as const
const rule = (id: number, extra: Partial<InboxRule> = {}): InboxRule => ({
  id, company_id: 1, sequence: id * 10, channel: null, flow: null, name: `rule ${id}`, active: true, match_kind: 'any', keywords: [], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true, team: null, assignee: null, tags: [],
  priority: null, ...extra,
})

interface Tenant { off?: readonly string[]; writable?: boolean; capabilities?: readonly string[] }
/** A manager of everything on a tenant with every module, unless the case takes something away. */
function context({ off = [], writable = true, capabilities = MANAGE, ...rest }: Tenant & Partial<InboxBoardContext> = {}): InboxBoardContext {
  return {
    t: (key, values) => (values ? `${key} ${JSON.stringify(values)}` : key),
    // The policy keeps what the tenant holds; only writing follows the lifecycle. A module in `off` is out of the policy.
    features: (key, level = false) => FEATURES.includes(key) && !off.includes(key) && (writable || level !== true),
    can: capability => capabilities.includes(capability),
    channel: WHATSAPP, teams: [{ id: 4 }], rules: [rule(1), rule(2)], ownCompany: companyId => companyId === 1, demo: false, draftAfter: undefined,
    ...rest,
  }
}
const ids = (units: readonly InboxBoardUnit[]) => units.map(unit => unit.id)
const draw = (options?: Parameters<typeof context>[0]) => boardUnits(context(options))
const find = (units: readonly InboxBoardUnit[], id: string) => units.find(unit => unit.id === id)!

describe('the units of the message journey', () => {
  it('draws the units in engine order for a WhatsApp channel', () => {
    expect(ids(draw())).toEqual(['start', 'opportunity', 'hours', 'rule-1', 'rule-2', 'distribution', 'general', 'alert', 'autoclose', 'survey'])
  })

  it('adds tiktok only for a TikTok channel, whose welcome LiwanOS does not send', () => {
    const units = draw({ channel: TIKTOK })
    expect(ids(units).slice(0, 4)).toEqual(['start', 'tiktok', 'opportunity', 'hours'])
    expect(find(units, 'hours').stops).toEqual(['hours', 'away'])
    expect(find(draw(), 'hours').stops).toEqual(['hours', 'welcome', 'away'])
  })

  it('draws no channel step without a channel', () => {
    const units = draw({ channel: null })
    expect(ids(units)).toEqual(['start', 'hours', 'rule-1', 'rule-2', 'distribution', 'general', 'alert', 'autoclose'])
    expect(find(units, 'hours').stops).toEqual(['hours'])
  })

  it('names the end step after the channel\'s team, and after the general inbox without one or with teams off', () => {
    const channel = { ...WHATSAPP, team: { id: 4, name: 'Reception' } }
    const end = (options?: Parameters<typeof context>[0]) => find(draw(options), 'general')
    expect(end({ channel })).toMatchObject({ label: 'Reception', condition: 'inboxBoard.general.teamCondition' })
    for (const options of [{}, { channel: { ...WHATSAPP, team: null } }, { channel, off: ['inbox.team'] }]) expect(end(options).label).toBe('inboxBoard.units.general.title')
  })

  it('changes nothing that had a settings page for a demo tenant', () => {
    const units = draw({ demo: true })
    for (const id of ['start', 'hours', 'distribution', 'general', 'survey']) expect(find(units, id).state, id).toBe('readonly')
    expect(find(units, 'rule-1').state).toBe('open')
    expect(find(units, 'general').stops).toEqual(['general', 'team-4'])
  })

  it('lets a demo tenant move what it could move otherwise', () => {
    for (const options of [{}, { channel: TIKTOK }, { capabilities: ['inbox.settings.manage'] }, { capabilities: ['inbox.automation.manage'] }, { writable: false }]) {
      const fixed = (demo: boolean) => Object.fromEntries(draw({ ...options, demo }).map(unit => [unit.id, unit.fixed]))
      expect(fixed(true), JSON.stringify(options)).toEqual(fixed(false))
    }
  })

  it('hides a rule bound to another channel and keeps channel-less rules', () => {
    const rules = [rule(1, { channel: { id: 2, name: 'Shop' } }), rule(2), rule(3, { channel: { id: 1, name: 'Support' } })]
    expect(ids(draw({ rules })).filter(id => id.startsWith('rule'))).toEqual(['rule-2', 'rule-3'])
  })

  it.each([
    ['tiktok', ['inbox.tiktok'], TIKTOK],
    ['opportunity', ['crm.enabled'], WHATSAPP],
    ['hours', ['inbox.automation', 'inbox.campaigns', 'inbox.team'], WHATSAPP],
    ['rule-1', ['inbox.automation'], WHATSAPP],
    ['alert', ['inbox.automation'], WHATSAPP],
    ['survey', ['inbox.automation'], WHATSAPP],
  ] as const)('drops %s with its module off', (id, off, channel) => {
    expect(ids(draw({ channel }))).toContain(id)
    expect(ids(draw({ channel, off }))).not.toContain(id)
  })

  it('keeps start, the general inbox and auto-close with every module off, and offers no team stop', () => {
    const units = draw({ off: FEATURES.filter(key => key !== 'inbox.enabled') })
    expect(ids(units)).toEqual(['start', 'distribution', 'general', 'autoclose'])
    expect(find(units, 'general').stops).toEqual(['general'])
  })

  it('keeps the distribution step in the shared box, where it is open to change with the inbox writable', () => {
    const shared = { off: ['inbox.team'] }
    expect(find(draw(shared), 'distribution')).toMatchObject({ state: 'open', stops: ['distribution'] })
    expect(find(draw({ ...shared, writable: false }), 'distribution').state).toBe('readonly')
    expect(find(draw({ ...shared, demo: true }), 'distribution').state).toBe('readonly')
    expect(find(draw({ ...shared, capabilities: ['inbox.automation.manage'] }), 'distribution').state).toBe('locked')
    expect(ids(draw({ off: ['inbox.enabled', 'inbox.team'] }))).not.toContain('distribution')
  })

  it('keeps the hours without their messages while another module still uses them', () => {
    expect(find(draw({ off: ['inbox.automation'] }), 'hours').stops).toEqual(['hours'])
  })

  it('drops a module kept for reading only on a tenant that can otherwise write', () => {
    const base = context()
    const units = boardUnits({ ...base, features: (key, level) => base.features(key, level) && !(level === true && key === 'inbox.automation') })
    expect(ids(units)).toEqual(['start', 'opportunity', 'hours', 'distribution', 'general', 'autoclose'])
  })

  it('marks every unit readonly, and none missing, on a tenant that can only read', () => {
    const units = draw({ writable: false })
    expect(ids(units)).toEqual(ids(draw()))
    expect(new Set(units.map(unit => unit.state))).toEqual(new Set(['readonly']))
    expect(units.every(unit => unit.fixed)).toBe(true)
    expect(find(units, 'general').stops).toEqual(['general', 'team-4'])
  })

  it('marks a unit readonly without its manage capability and locked without its read capability', () => {
    const states = (...capabilities: string[]) => Object.fromEntries(draw({ capabilities }).map(unit => [unit.id, unit.state]))
    expect(states('inbox.settings.manage')).toEqual({
      'start': 'locked', 'opportunity': 'locked', 'hours': 'open', 'rules': 'locked', 'distribution': 'open', 'general': 'open',
      'alert': 'open', 'autoclose': 'open', 'survey': 'locked',
    })
    expect(states('inbox.automation.manage')).toMatchObject({ 'start': 'readonly', 'hours': 'open', 'rule-1': 'open', 'distribution': 'locked', 'general': 'readonly', 'alert': 'locked', 'survey': 'open' })
    expect(states('inbox.channels.manage')).toMatchObject({ start: 'open', opportunity: 'locked', hours: 'locked', general: 'readonly' })
  })

  it('opens no stop of a locked unit, and names the messages a settings manager may not read', () => {
    const units = draw({ capabilities: ['inbox.settings.manage'] })
    expect(find(units, 'survey')).toMatchObject({ stops: [], fixed: true })
    expect(find(units, 'hours')).toMatchObject({ stops: ['hours'], lockedStops: ['welcome', 'away'] })
    expect(find(draw(), 'hours').lockedStops).toEqual([])
  })

  it('draws the rules of the working company only, whichever channel a branch rule is for', () => {
    const units = draw({ rules: [rule(1), rule(2, { company_id: 2 }), rule(3, { company_id: 2, channel: { id: 1, name: 'Support' } })] })
    expect(ids(units).filter(id => id.startsWith('rule'))).toEqual(['rule-1'])
  })

  it('draws one locked title for the rules a user may not read, between the hours and the distribution', () => {
    const units = draw({ rules: [], capabilities: ['inbox.settings.manage'] })
    expect(ids(units)).toEqual(['start', 'opportunity', 'hours', 'rules', 'distribution', 'general', 'alert', 'autoclose', 'survey'])
    expect(find(units, 'rules')).toMatchObject({ state: 'locked', stops: [], fixed: true })
    expect(ids(draw({ rules: [], capabilities: ['inbox.settings.manage'], off: ['inbox.automation'] }))).not.toContain('rules')
    expect(ids(draw({ rules: [] }))).not.toContain('rules')
  })

  it('draws the draft after its rule, first without one, and only for a rule manager', () => {
    const order = (draftAfter: number | null | undefined, capabilities = MANAGE) => ids(draw({ draftAfter, capabilities })).filter(id => /^(?:hours|rule|new)/.test(id))
    expect(order(1)).toEqual(['hours', 'rule-1', 'new', 'rule-2'])
    expect(order(null)).toEqual(['hours', 'new', 'rule-1', 'rule-2'])
    // A rule that is gone, or belongs to another channel, gives no place: the draft goes first, as `insertAfter` saves it.
    expect(order(99)).toEqual(['hours', 'new', 'rule-1', 'rule-2'])
    expect(order(1, ['inbox.settings.manage'])).not.toContain('new')
    // The draft has no stored place.
    expect(find(draw({ draftAfter: 1 }), 'new').fixed).toBe(true)
  })
})

describe('the words on the board', () => {
  it.each([['ar', { ...arCommon, ...arInbox, ...arBoard }], ['en', { ...enCommon, ...enInbox, ...enBoard }]] as const)('asks only for messages the %s locale has', (_locale, messages) => {
    const asked = new Set<string>()
    const ctx = context({ channel: { ...TIKTOK, team: { id: 4, name: 'Reception' } }, draftAfter: 1, t: (key) => { asked.add(key); return key } })
    boardEdges(boardUnits(ctx), ctx)
    boardUnits({ ...ctx, can: () => false })
    const has = (key: string) => typeof key.split('.').reduce<unknown>((node, part) => (node as Record<string, unknown> | undefined)?.[part], messages) === 'string'
    expect(asked.size).toBeGreaterThan(10)
    expect([...asked].filter(key => !has(key))).toEqual([])
  })

  it('calls a rule by its own name and says what it waits for', () => {
    const units = draw({ rules: [rule(1, { match_kind: 'contains', keywords: ['price', 'cost'] }), rule(2), rule(3, { match_kind: 'flow', flow: { id: 6, name: 'Visit' }, flow_field_key: 'service', flow_answer_value: 'o1' })] })
    expect(find(units, 'rule-3').condition).toBe('inbox.automation.rules.match.flow: Visitapp.listSeparatorservice: o1')
    expect(find(units, 'rule-1')).toMatchObject({ label: 'rule 1', condition: 'inbox.automation.rules.match.contains: priceapp.listSeparatorcost' })
    expect(find(units, 'rule-2').condition).toBe('inbox.automation.rules.match.any')
  })
})

describe('the connections', () => {
  const edgesOf = (options?: Parameters<typeof context>[0]) => {
    const ctx = context(options)
    return boardEdges(boardUnits(ctx), ctx)
  }

  it('joins each unit to the next and says what a rule does to the ones after it', () => {
    const edges = edgesOf({ rules: [rule(1), rule(2, { stop: false })] })
    expect(edges.map(edge => [edge.from, edge.to]).slice(0, 5)).toEqual([
      ['start', 'opportunity'], ['opportunity', 'hours'], ['hours', 'rule-1'], ['rule-1', 'rule-2'], ['rule-2', 'distribution'],
    ])
    expect(edges.filter(edge => edge.label).map(edge => [edge.from, edge.label])).toEqual([['rule-1', 'inboxBoard.edges.stop'], ['rule-2', 'inboxBoard.edges.continue']])
  })

  it('offers a rule after the hours and after every rule, to a rule manager only', () => {
    const offered = (options?: Parameters<typeof context>[0]) => edgesOf(options).filter(edge => edge.addLabel).map(edge => edge.from)
    expect(offered()).toEqual(['hours', 'rule-1', 'rule-2'])
    expect(offered({ rules: [] })).toEqual(['hours'])
    expect(offered({ writable: false })).toEqual([])
    expect(offered({ capabilities: ['inbox.settings.manage'] })).toEqual([])
    expect(offered({ off: ['inbox.automation'] })).toEqual([])
  })

  it('takes a rule dropped on the first step after the rules, with or without teams', () => {
    const targets = (options?: Parameters<typeof context>[0]) => draw(options).filter(unit => unit.target).map(unit => unit.id)
    expect(targets()).toEqual(['rule-1', 'rule-2', 'distribution'])
    expect(targets({ off: ['inbox.team'] })).toEqual(['rule-1', 'rule-2', 'distribution'])
    expect(targets({ writable: false })).toEqual([])
  })
})

describe('links to a step', () => {
  const parse = (query: Record<string, string>, options?: Parameters<typeof context>[0]) => parseNodeQuery(query, draw(options))

  it('parses rule-2.when, team-4, new with after', () => {
    expect(parse({ node: 'rule-2.when' }).stop).toBe('rule-2.when')
    expect(parse({ node: 'team-4' }).stop).toBe('team-4')
    expect(parse({ node: 'new', after: '1' }, { draftAfter: 1 })).toEqual({ stop: 'new', after: 1 })
    expect(parse({ node: 'new' }, { draftAfter: null })).toEqual({ stop: 'new', after: null })
    expect(parse({})).toEqual({ stop: null, after: null })
    expect(parse({ node: 'new', after: '99' }, { draftAfter: 99 })).toEqual({ stop: 'new', after: null })
    expect(parse({ node: 'hours', after: '1' })).toEqual({ stop: 'hours', after: null })
  })

  it.each([
    ['a rule that does not exist', { node: 'rule-999.when' }, {}],
    ['a rule of another channel', { node: 'rule-1.when' }, { rules: [rule(1, { channel: { id: 2, name: 'Shop' } })] }],
    ['a rule of a branch', { node: 'rule-1.when' }, { rules: [rule(1, { company_id: 2 })] }],
    ['a team while teams are off', { node: 'team-4' }, { off: ['inbox.team'] }],
    ['a team that does not exist', { node: 'team-5' }, {}],
    ['a new team without the right to add one', { node: 'team-new' }, { capabilities: ['inbox.automation.manage'] }],
    ['the welcome on TikTok', { node: 'welcome' }, { channel: TIKTOK }],
    ['a step the user may not read', { node: 'survey' }, { capabilities: ['inbox.settings.manage'] }],
    ['a rule without its part', { node: 'rule-1' }, {}],
    ['a word that names nothing', { node: 'nothing' }, {}],
  ] as const)('returns no stop for %s', (_name, query, options) => {
    expect(parse(query, options).stop).toBeNull()
  })

  it('finds the unit, the panel and the draft of a stop', () => {
    const units = draw({ draftAfter: null })
    const panel = (stop: string) => panelOfStop(stop, find(units, unitOfStop(stop)))
    expect(['rule-1.then', 'welcome', 'away', 'team-4', 'team-new', 'survey'].map(unitOfStop)).toEqual(['rule-1', 'hours', 'hours', 'general', 'general', 'survey'])
    expect(['rule-1.then', 'new', 'hours', 'welcome', 'away', 'general', 'team-4', 'survey'].map(panel)).toEqual(['Rule', 'Rule', 'Hours', 'AutoMessage', 'AutoMessage', 'General', 'Team', 'Survey'])
    // The three parts of a rule are one draft; two messages or two teams are not.
    expect(draftOfStop('rule-1.when')).toBe(draftOfStop('rule-1.after'))
    expect(draftOfStop('welcome')).not.toBe(draftOfStop('away'))
    expect(draftOfStop('team-4')).not.toBe(draftOfStop('team-5'))
  })
})

describe('the list the channel picker reads', () => {
  it.each([
    ['a rule manager', ['inbox.automation.manage'], [], 'work'],
    ['a rule manager without automation who also runs the channels', ['inbox.automation.manage', 'inbox.channels.manage'], ['inbox.automation'], 'channels'],
    ['a channel manager', ['inbox.channels.manage'], [], 'channels'],
    ['a settings manager who also runs campaigns', ['inbox.settings.manage', 'inbox.campaigns.manage'], [], 'automation'],
    ['a settings manager', ['inbox.settings.manage'], [], null],
  ] as const)('for %s', (_name, capabilities, off, source) => {
    expect(boardChannelSource(context({ capabilities, off }))).toBe(source)
  })
})

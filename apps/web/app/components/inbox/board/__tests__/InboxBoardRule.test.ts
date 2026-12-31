import { describe, expect, it } from 'vitest'
import type { InboxRule } from '@liwan/contracts'
import { findNodes, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { FORM, mountBoard, rule, settle, texts, type BoardOptions, type Screen } from './boardHarness'

const TEXT: Partial<InboxRule> = { match_kind: 'contains', keywords: ['price'], reply: { body: 'The list' }, resolve: false }
const open = (options: BoardOptions = {}) => mountBoard({ path: '/inbox/rules?node=rule-1.when', rules: [rule(1, null, TEXT), rule(2), rule(3, 2)], ...options })
const draftNew = (options: BoardOptions = {}) => open({ path: '/inbox/rules?node=new&after=1', ...options })
/** Fills a new rule until it can be saved. */
async function complete(screen: Screen) {
  await screen.set('inbox-rule-name', 'Prices')
  await screen.set('inbox-rule-keywords', ['price'])
  await screen.set('inbox-rule-parts', 'then')
  await screen.set('inbox-rule-reply-enabled', false)
  await screen.set('inbox-rule-resolve', true)
}
const save = async (screen: Screen) => { (screen.byId('inbox-board-panel')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }
const savable = (screen: Screen) => screen.byId('inbox-board-panel-save')!.props.disabled === false
const shown = (screen: Screen, part: string) => (screen.byId(`inbox-rule-${part}`) as HostNode & { style: { display?: string } }).style.display !== 'none'
const text = (screen: Screen, id: string) => texts(screen.byId(id)!)
/** What the draft still needs, as words or as the link to its part. */
const missing = (screen: Screen) => (screen.byId('inbox-rule-problem-open')?.props.label ?? (screen.byId('inbox-rule-problem') ? text(screen, 'inbox-rule-problem') : null))

describe('a rule group on the board', () => {
  it('the group shows when, then, after and a team card; an empty card opens the then tab', async () => {
    const screen = await mountBoard({ rules: [
      rule(1, null, { ...TEXT, name: 'Prices', keywords: ['price', 'cost'], hours: 'outside', team: { id: 4, name: 'Reception' }, tags: [{ id: 1, name: 'lead' }], priority: 'high' }),
      rule(2, null, { stop: false, active: false }),
    ] })
    expect(screen.errors).toEqual([])
    expect(text(screen, 'inbox-board-rule-1')).toContain('Prices')
    expect(text(screen, 'inbox-board-rule-1.when')).toContain('match.contains: priceapp.listSeparatorcost')
    expect(text(screen, 'inbox-board-rule-1.when')).toContain('hours.outside')
    const then = text(screen, 'inbox-board-rule-1.then')
    for (const words of ['The list', 'rule.reply.text', 'actions.tag lead', 'actions.priority inbox.priorities.high']) expect(then).toContain(words)
    expect(then).not.toContain('resolveAction')
    // The corner names the team once.
    expect(then).not.toContain('Reception')
    expect(text(screen, 'inbox-board-rule-1.after')).toContain('inboxBoard.rule.stops')
    expect(text(screen, 'inbox-board-rule-2.after')).toContain('inboxBoard.rule.continues')
    // Each part opens its own tab.
    expect(['when', 'then', 'after'].map(part => screen.byId(`inbox-board-rule-1.${part}`)!.props['data-stop'])).toEqual(['rule-1.when', 'rule-1.then', 'rule-1.after'])

    expect(text(screen, 'inbox-board-rule-1-team')).toBe('Reception')
    await screen.click('inbox-board-rule-1-team')
    expect(screen.query()).toEqual({ node: 'team-4' })
    expect(text(screen, 'inbox-board-rule-2-team')).toBe('inboxBoard.rule.noTeam')
    await screen.click('inbox-board-rule-2-team')
    expect(screen.query()).toEqual({ node: 'rule-2.then' })
    // The card repeats a stop, so it is not one: two with one id would trap the arrow keys.
    const stops = findNodes(screen.root, node => 'data-stop' in node.props).map(node => node.props['data-stop'])
    expect(new Set(stops).size).toBe(stops.length)
  })

  it('names the form field and the answer a rule asks for', async () => {
    const asks = { match_kind: 'flow', flow: { id: 6, name: 'Visit' }, flow_field_key: 'service', flow_answer_value: 'o1' } as const
    const screen = await mountBoard({ rules: [rule(1, 1, asks)] })
    expect(text(screen, 'inbox-board-rule-1.when')).toContain('Visitapp.listSeparatorService: Checkup')
    // A form switched off stays readable, and so do its words; one that was never held is not asked for.
    const kept = await mountBoard({ rules: [rule(1, 1, asks)], retained: ['inbox.flows'] })
    expect(text(kept, 'inbox-board-rule-1.when')).toContain('Visitapp.listSeparatorService: Checkup')
    const without = await mountBoard({ rules: [rule(1, 1, asks)], off: ['inbox.flows'] })
    expect(text(without, 'inbox-board-rule-1.when')).toContain('Visitapp.listSeparatorservice: o1')
    expect(without.requests.some(([, path]) => path.startsWith('/flows'))).toBe(false)
  })

  it('says nothing of the stored team and assignee while the team module is off: the rule assigns nobody', async () => {
    const assigns = rule(1, null, { team: { id: 4, name: 'Reception' }, assignee: { id: 8, name: 'Sara' } })
    const on = await mountBoard({ rules: [assigns] })
    expect(text(on, 'inbox-board-rule-1.then')).toContain('actions.assignee Sara')
    const screen = await mountBoard({ retained: ['inbox.team'], rules: [assigns] })
    expect(text(screen, 'inbox-board-rule-1.then')).toContain('resolveAction')
    for (const name of ['Reception', 'Sara']) expect(text(screen, 'inbox-board-rule-1')).not.toContain(name)
    expect(screen.byId('inbox-board-rule-1-team')).toBeFalsy()
  })

  it('a rule that is not saved yet is its title alone, and one stop', async () => {
    const screen = await draftNew()
    expect(screen.byId('inbox-board-new')!.props['data-stop']).toBe('new')
  })
})

describe('the panel of a rule', () => {
  it('one draft across the three tabs: switching tabs keeps edits and asks nothing', async () => {
    const screen = await open()
    expect(screen.errors).toEqual([])
    expect([shown(screen, 'when'), shown(screen, 'then'), shown(screen, 'after')]).toEqual([true, false, false])
    await screen.set('inbox-rule-name', 'Renamed')
    await screen.set('inbox-rule-keywords', ['price', 'cost'])
    await screen.set('inbox-rule-parts', 'then')
    expect(screen.query()).toEqual({ node: 'rule-1.then' })
    expect(shown(screen, 'then')).toBe(true)
    await screen.set('inbox-rule-resolve', true)
    await screen.act('update:selected', 'rule-1.after')
    await screen.set('inbox-rule-stop', false)
    await screen.set('inbox-rule-parts', 'when')
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.valueOf('inbox-rule-keywords')).toEqual(['price', 'cost'])

    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/rules/1', expect.objectContaining({ name: 'Renamed', keywords: ['price', 'cost'], resolve: true, stop: false, reply: { body: 'The list' } })]])
    // Saved, still open, and nothing left to ask about.
    expect(screen.valueOf('inbox-rule-name')).toBe('Renamed')
    expect(savable(screen)).toBe(false)
    await screen.act('update:selected', 'hours')
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.query()).toEqual({ node: 'hours' })
  })

  it('another step asks before it drops the edits, a half-written reply of a new rule included', async () => {
    // The reply cannot be built before or after the edit, so the write alone would not show it.
    const screen = await draftNew()
    const reply = findNodes(screen.byId('inbox-rule-reply')!, node => node.type === 'InboxAutoContentEditor')[0]!
    ;(reply.props.modelValue as { mode: string; interactive: { body: string } }).mode = 'interactive'
    ;(reply.props.modelValue as { interactive: { body: string } }).interactive.body = 'Pick one'
    await settle()
    expect(savable(screen)).toBe(false)
    await screen.act('update:selected', 'hours')
    expect(screen.byId('question')).toBeTruthy()
  })

  it('Save is off until the draft has a condition and one action', async () => {
    const screen = await draftNew()
    const problem = () => missing(screen)
    expect([savable(screen), problem()]).toEqual([false, 'inboxBoard.rule.nameRequired'])
    await screen.set('inbox-rule-name', 'Prices')
    expect([savable(screen), problem()]).toEqual([false, 'inbox.automation.rules.keywordsRequired'])
    await screen.set('inbox-rule-keywords', ['price'])
    expect([savable(screen), problem()]).toEqual([false, 'inbox.automation.contentRequired'])
    await screen.set('inbox-rule-reply-enabled', false)
    expect([savable(screen), problem()]).toEqual([false, 'inbox.automation.rules.actionRequired'])
    await save(screen)
    expect(screen.writes()).toEqual([])
    await screen.set('inbox-rule-priority', 'high')
    expect([savable(screen), problem()]).toEqual([true, null])
  })

  it('the line that says what is missing opens the part that has it', async () => {
    const screen = await draftNew()
    const link = () => screen.byId('inbox-rule-problem-open')
    // The name is above the parts, in sight whichever is open.
    expect(link()).toBeFalsy()
    await screen.set('inbox-rule-name', 'Prices')
    // The words are asked for on the open part.
    expect(link()).toBeFalsy()
    await screen.set('inbox-rule-keywords', ['price'])
    expect(link()!.props.label).toBe('inbox.automation.contentRequired')
    await screen.click('inbox-rule-problem-open')
    expect(shown(screen, 'then')).toBe(true)
    expect(link()).toBeFalsy()
    expect(missing(screen)).toBe('inbox.automation.contentRequired')

    const stored = await open()
    await stored.set('inbox-rule-parts', 'after')
    await stored.set('inbox-rule-keywords', [])
    await stored.click('inbox-rule-problem-open')
    expect(stored.query()).toEqual({ node: 'rule-1.when' })
    expect(stored.byId('question')).toBeFalsy()
  })

  it('a new rule posts once, then reorders with its id right after "after"', async () => {
    const screen = await draftNew()
    await complete(screen)
    // The open tab of a draft is not in the address.
    expect(screen.query()).toEqual({ node: 'new', after: '1' })
    await save(screen)
    const [post, reorder] = screen.writes()
    expect(post).toEqual(['POST', '/rules', expect.objectContaining({ name: 'Prices', match_kind: 'contains', keywords: ['price'], reply: null, resolve: true, channel_id: null, team_id: null })])
    expect(reorder).toEqual(['POST', '/rules/reorder', { ids: [1, 93, 2, 3] }])
    expect(screen.writes()).toHaveLength(2)
    expect(screen.query()).toEqual({ node: 'rule-93.then' })
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id).slice(2, 5)).toEqual(['rule-1', 'rule-93', 'rule-2'])
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inbox.settings.saved', color: 'success' })
    expect(screen.byId('question')).toBeFalsy()
  })

  it('when the reorder fails the saved rule is selected, the user is told, and the next Save is a PATCH', async () => {
    const screen = await draftNew({ refuse: path => path === '/rules/reorder' })
    await complete(screen)
    await save(screen)
    expect(screen.query()).toEqual({ node: 'rule-93.then' })
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id).slice(2, 5)).toEqual(['rule-1', 'rule-2', 'rule-93'])
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.rule.notPlaced', description: 'the server said no', color: 'warning' })
    await screen.set('inbox-rule-name', 'Costs')
    await save(screen)
    expect(screen.writes().map(([method, path]) => `${method} ${path}`)).toEqual(['POST /rules', 'POST /rules/reorder', 'PATCH /rules/93'])
  })

  it('a new rule of another channel opens on the board of that channel', async () => {
    const screen = await draftNew()
    await complete(screen)
    await screen.set('inbox-rule-channel', '2')
    await save(screen)
    expect(screen.query()).toEqual({ node: 'rule-93.then', channel: '2' })
    expect(screen.valueOf('inbox-board-channel')).toBe(2)
  })

  it('a refused new rule keeps its draft, and names the field on its tab', async () => {
    const refusal = Object.assign(new Error('Words are needed'), { field: 'keywords' })
    const screen = await draftNew({ refuse: (path, { method }) => path === '/rules' && method === 'POST' && refusal })
    await complete(screen)
    await save(screen)
    expect(screen.query()).toEqual({ node: 'new', after: '1' })
    expect(shown(screen, 'when')).toBe(true)
    expect(findNodes(screen.byId('inbox-rule-when')!, node => node.props.error === 'Words are needed')).toHaveLength(1)
    expect(savable(screen)).toBe(true)
  })

  it('a refusal without a field here is shown above the tabs', async () => {
    const screen = await open({ refuse: (_path, { method }) => method === 'PATCH' })
    await screen.set('inbox-rule-name', 'Renamed')
    await save(screen)
    expect(screen.byId('inbox-rule-error')).toBeTruthy()
    expect(screen.valueOf('inbox-rule-name')).toBe('Renamed')
  })

  it('forgets a refusal with the draft it was about', async () => {
    const refusal = Object.assign(new Error('Taken'), { field: 'name' })
    const screen = await open({ refuse: (_path, { method }) => method === 'PATCH' && refusal })
    const refused = () => findNodes(screen.root, node => node.props.error === 'Taken').length
    await screen.set('inbox-rule-name', 'Renamed')
    await save(screen)
    expect(refused()).toBe(1)
    await screen.set('inbox-rule-name', 'rule 1')
    screen.server.rules = screen.server.rules.map(item => (item.id === 1 ? { ...item, name: 'Theirs' } : item))
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'rules'] })
    await settle()
    expect(screen.valueOf('inbox-rule-name')).toBe('Theirs')
    expect(refused()).toBe(0)
  })

  it('a rule moved to another channel leaves this board without a warning', async () => {
    const screen = await open()
    await screen.set('inbox-rule-channel', '2')
    await save(screen)
    expect(screen.query()).toEqual({})
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inbox.settings.saved', color: 'success' })
  })

  it('shows what somebody else saved, unless the reader has edits', async () => {
    const screen = await open()
    const elsewhere = async (name: string) => {
      screen.server.rules = screen.server.rules.map(item => (item.id === 1 ? { ...item, name } : item))
      await screen.queries.invalidateQueries({ queryKey: ['inbox', 'rules'] })
      await settle()
    }
    await elsewhere('Theirs')
    expect(screen.valueOf('inbox-rule-name')).toBe('Theirs')
    await screen.set('inbox-rule-name', 'Mine')
    await elsewhere('Again')
    expect(screen.valueOf('inbox-rule-name')).toBe('Mine')
  })

  it('Cancel drops the edits and closes without a question', async () => {
    const screen = await open()
    await screen.set('inbox-rule-name', 'Renamed')
    await screen.click('inbox-board-panel-cancel')
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.query()).toEqual({})
    expect(screen.writes()).toEqual([])
  })

  it('move up and move down send the full id list', async () => {
    const screen = await open({ path: '/inbox/rules?node=rule-2.when', rules: [rule(1), rule(3, 2), rule(2)] })
    expect(screen.byId('inbox-rule-down')!.props.disabled).toBe(true)
    await screen.click('inbox-rule-up')
    // It passes the rule above it on this board; the hidden one keeps its place among the rest.
    expect(screen.writes()).toEqual([['POST', '/rules/reorder', { ids: [2, 1, 3] }]])
    expect(screen.byId('inbox-rule-up')!.props.disabled).toBe(true)
    await screen.click('inbox-rule-down')
    expect(screen.writes().at(-1)).toEqual(['POST', '/rules/reorder', { ids: [1, 2, 3] }])
  })

  it('moves past the rules of the working company, and names a branch rule in the order it sends', async () => {
    const screen = await open({ path: '/inbox/rules?node=rule-2.when', rules: [rule(1), rule(3, null, { company_id: 2 }), rule(2)] })
    expect(screen.byId('inbox-rule-down')!.props.disabled).toBe(true)
    await screen.click('inbox-rule-up')
    expect(screen.writes()).toEqual([['POST', '/rules/reorder', { ids: [2, 1, 3] }]])
  })

  it('a move keeps the edits, and a refused one is told', async () => {
    const screen = await open({ refuse: path => path === '/rules/reorder' })
    await screen.set('inbox-rule-name', 'Renamed')
    await screen.click('inbox-rule-down')
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.reorderFailed', description: 'the server said no', color: 'error' })
    expect(screen.valueOf('inbox-rule-name')).toBe('Renamed')
  })

  it('delete asks inline and closes the panel', async () => {
    const screen = await open()
    // Unsaved edits go with the rule, and nobody is warned about them.
    await screen.set('inbox-rule-name', 'Renamed')
    await screen.click('inbox-rule-delete')
    expect(screen.writes()).toEqual([])
    await screen.click('inline-confirm-action')
    expect(screen.writes()).toEqual([['DELETE', '/rules/1']])
    expect(screen.query()).toEqual({})
    expect(screen.byId('panel')).toBeFalsy()
    expect(screen.byId('inbox-board-rule-1')).toBeFalsy()
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.toast).not.toHaveBeenCalled()
  })

  it('a refused delete keeps the rule and says why', async () => {
    const screen = await open({ refuse: (_path, { method }) => method === 'DELETE' })
    await screen.click('inbox-rule-delete')
    await screen.click('inline-confirm-action')
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'the server said no', color: 'error' })
    expect(screen.query()).toEqual({ node: 'rule-1.when' })
  })

  it('the new-tag field shows only with inbox.settings.manage and selects the created tag', async () => {
    const without = await open({ path: '/inbox/rules?node=rule-1.then', capabilities: ['inbox.automation.manage'] })
    expect(without.byId('inbox-rule-tags')).toBeTruthy()
    expect(without.byId('inbox-tag-name')).toBeFalsy()

    const screen = await open({ path: '/inbox/rules?node=rule-1.then' })
    await screen.set('inbox-tag-name', '  lead ')
    const enter = { key: 'Enter', isComposing: false, prevented: false, preventDefault() { this.prevented = true } }
    ;(screen.byId('inbox-tag-name')!.props.onKeydown as (event: unknown) => void)(enter)
    await settle()
    // Enter adds the tag and leaves the rule unsaved.
    expect(enter.prevented).toBe(true)
    expect(screen.writes()).toEqual([['POST', '/tags', { name: 'lead' }]])
    expect(screen.valueOf('inbox-rule-tags')).toEqual([51])
    expect(screen.byId('inbox-rule-tags')!.props.items).toContainEqual({ id: 51, name: 'lead' })
    expect(screen.valueOf('inbox-tag-name')).toBe('')
    expect(savable(screen)).toBe(true)
  })

  it('readonly shows every field disabled and no Save', async () => {
    const screen = await open({ writable: false })
    const fields = ['name', 'channel', 'active', 'match', 'keywords', 'hours', 'reply-enabled', 'reply', 'assignee', 'team', 'tags', 'priority', 'resolve', 'stop']
    expect(fields.filter(field => screen.byId(`inbox-rule-${field}`)!.props.disabled !== true)).toEqual([])
    for (const control of ['inbox-board-panel-save', 'inbox-board-panel-cancel', 'inbox-rule-delete', 'inbox-rule-up', 'inbox-tag-name', 'inbox-rule-problem']) expect(screen.byId(control), control).toBeFalsy()
    // The tabs still open.
    await screen.set('inbox-rule-parts', 'after')
    expect(screen.query()).toEqual({ node: 'rule-1.after' })
  })
})

describe('the team and assignee of a rule while the team module is off', () => {
  const stored = { team: { id: 4, name: 'Reception' }, assignee: { id: 8, name: 'Sara' } }
  const off = { path: '/inbox/rules?node=rule-1.then', retained: ['inbox.team'] }
  const PICKERS = ['inbox-rule-team', 'inbox-rule-assignee']

  it('offers neither, asks for no list of them, and leaves both out of an edit', async () => {
    const on = await open({ path: off.path, rules: [rule(1, null, { ...TEXT, ...stored })] })
    for (const picker of PICKERS) expect(on.byId(picker), picker).toBeTruthy()
    const screen = await open({ ...off, rules: [rule(1, null, { ...TEXT, ...stored })] })
    expect(screen.byId('inbox-rule-tags')).toBeTruthy()
    for (const picker of PICKERS) expect(screen.byId(picker), picker).toBeFalsy()
    expect(screen.requests.filter(([, path]) => ['/teams', '/agents'].includes(path))).toEqual([])
    await screen.set('inbox-rule-name', 'Renamed')
    await save(screen)
    const body = screen.writes()[0]![2]
    expect(body).toMatchObject({ name: 'Renamed' })
    for (const field of ['team_id', 'assignee_id']) expect(body).not.toHaveProperty(field)
    // Kept, and in force again when the module returns.
    expect(screen.server.rules[0]).toMatchObject(stored)
  })

  it('still renames a rule that only assigns', async () => {
    const screen = await open({ ...off, rules: [rule(1, null, { ...stored, resolve: false })] })
    await screen.set('inbox-rule-name', 'Renamed')
    await save(screen)
    expect(screen.server.rules[0]).toMatchObject({ name: 'Renamed', ...stored })
  })

  it('a new rule names neither', async () => {
    const screen = await draftNew({ retained: ['inbox.team'] })
    await complete(screen)
    for (const picker of PICKERS) expect(screen.byId(picker), picker).toBeFalsy()
    await save(screen)
    expect(screen.writes()[0]![2]).toMatchObject({ team_id: null, assignee_id: null })
  })
})

describe('what a channel carries', () => {
  it('offers the channels the board can show, and keeps naming a stored one it cannot', async () => {
    const offered = (screen: Screen) => (screen.byId('inbox-rule-channel')!.props.items as { value: string }[]).map(({ value }) => value)
    const all = await open()
    expect(offered(all)).toEqual(['any', '1', '2'])
    const screen = await open({ off: ['inbox.tiktok'] })
    expect(offered(screen)).toEqual(['any', '1'])
    // A parent session also lists the channels of its branches.
    const parent = await open({ prepare: (server) => { server.channels.push({ id: 3, name: 'Branch', kind: 'whatsapp', team: null, company_id: 2 }) } })
    expect(offered(parent)).toEqual(['any', '1', '2'])
    // A channel that is no longer listed at all stays the choice of its rule.
    const gone = await open({ rules: [rule(1, 1, TEXT)] })
    gone.server.channels = gone.server.channels.map(channel => ({ ...channel, id: 7 }))
    await gone.queries.invalidateQueries({ queryKey: ['inbox', 'automation-channels'] })
    await settle()
    expect(gone.byId('inbox-rule-channel')!.props.items).toContainEqual({ value: '1', label: 'channel 1' })
  })

  it('a form rule needs its channel, its form and the answer it asks for', async () => {
    const screen = await draftNew()
    await screen.set('inbox-rule-name', 'Visits')
    await screen.set('inbox-rule-match', 'flow')
    await screen.set('inbox-rule-reply-enabled', false)
    await screen.set('inbox-rule-resolve', true)
    const problem = () => missing(screen)
    expect(problem()).toBe('inbox.automation.rules.flowNeedsChannel')
    await screen.set('inbox-rule-channel', '1')
    expect(problem()).toBe('inbox.automation.rules.flowRequired')
    await screen.set('inbox-rule-flow', FORM.id)
    expect(screen.byId('inbox-rule-flow-field')!.props.items).toEqual([
      { value: '__any__', label: 'inbox.automation.rules.flowFieldAny' }, { value: 'service', label: 'Service' }, { value: 'topics', label: 'Topics' },
      { value: 'consent', label: 'Consent' }, { value: 'day', label: 'Day' }, { value: 'city', label: 'City' },
    ])
    await screen.set('inbox-rule-flow-field', 'service')
    expect(problem()).toBe('inbox.automation.rules.flowAnswerRequired')
    expect(screen.byId('inbox-rule-flow-answer')!.props.items).toEqual([{ value: 'o1', label: 'Checkup' }, { value: 'o2', label: 'Follow up' }])
    await screen.set('inbox-rule-flow-answer', 'o1')
    await save(screen)
    expect(screen.writes()[0]![2]).toMatchObject({ channel_id: 1, match_kind: 'flow', flow_id: 6, flow_field_key: 'service', flow_answer_value: 'o1', keywords: [] })
  })

  it('another channel drops the form and its answer', async () => {
    const asks = { match_kind: 'flow', flow: { id: 6, name: 'Visit' }, flow_field_key: 'service', flow_answer_value: 'o1' } as const
    const screen = await open({ rules: [rule(1, 1, asks)] })
    // Untouched, whatever has loaded since.
    expect(savable(screen)).toBe(false)
    expect(screen.valueOf('inbox-rule-flow')).toBe(6)
    await screen.set('inbox-rule-channel', 'any')
    expect(screen.valueOf('inbox-rule-flow')).toBeNull()
    expect(screen.byId('inbox-rule-flow-field')).toBeFalsy()
  })

  it('names the stored form while the forms module is off, and saves it as it is', async () => {
    const screen = await open({ retained: ['inbox.flows'], rules: [rule(1, 1, { match_kind: 'flow', flow: { id: 6, name: 'Visit' } })] })
    expect(text(screen, 'inbox-rule-flow-name')).toBe('Visit')
    expect(screen.byId('inbox-rule-flow')).toBeFalsy()
    await screen.set('inbox-rule-name', 'Renamed')
    await save(screen)
    expect(screen.writes()[0]![2]).toMatchObject({ match_kind: 'flow', flow_id: 6 })
    const matches = async (options: BoardOptions) => ((await draftNew(options)).byId('inbox-rule-match')!.props.items as { value: string }[]).map(({ value }) => value)
    expect(await matches({})).toContain('flow')
    expect(await matches({ retained: ['inbox.flows'] })).not.toContain('flow')
  })

  it('offers the cart match only while the catalog module is on, and keeps a stored one', async () => {
    const catalog = { extra: ['inbox.catalog'] }
    const matches = (screen: Screen) => (screen.byId('inbox-rule-match')!.props.items as { value: string }[]).map(({ value }) => value)
    expect(matches(await draftNew(catalog))).toContain('order')
    expect(matches(await draftNew({ ...catalog, retained: ['inbox.catalog'] }))).not.toContain('order')
    expect(matches(await open({ ...catalog, retained: ['inbox.catalog'], rules: [rule(1, 1, { match_kind: 'order' })] }))).toContain('order')
  })

  it('fits a stored rule to TikTok without calling it an edit, and says why its reply is empty', async () => {
    const products = { commerce: { type: 'catalog_message', body: 'Products', footer: null, thumbnail_product_retailer_id: null } } as const
    const screen = await open({ path: '/inbox/rules?channel=2&node=rule-1.then', rules: [rule(1, 2, { match_kind: 'order', reply: products })] })
    expect(screen.valueOf('inbox-rule-match')).toBe('contains')
    expect(screen.byId('inbox-rule-match')!.props.items).not.toContainEqual(expect.objectContaining({ value: 'order' }))
    expect(screen.byId('inbox-rule-product-reply-dropped')).toBeTruthy()
    await screen.act('update:selected', 'hours')
    expect(screen.byId('question')).toBeFalsy()
  })

  it('holds a reply to the limits of a Twilio channel, and a rule of every channel to none', async () => {
    const long = { body: 'a'.repeat(1601) }
    const screen = await open({ rules: [rule(1, null, { ...TEXT, reply: long })] })
    screen.server.channels = [{ id: 5, company_id: 1, name: 'Twilio', kind: 'whatsapp', team: null, provider: 'twilio', has_meta: false }, ...screen.server.channels]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'automation-channels'] })
    await settle()
    expect(screen.byId('inbox-rule-problem')).toBeFalsy()
    await screen.set('inbox-rule-channel', '5')
    expect(missing(screen)).toBe('inbox.automation.contentRequired')
    expect(savable(screen)).toBe(false)
  })
})

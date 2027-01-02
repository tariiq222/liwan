import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { mountBoard, rule, settle, texts, type BoardOptions } from './boardHarness'

/** The board with one panel that says what it was given, for the working hours, the messages and the rules only. */
async function mount(options: BoardOptions = {}) {
  const panel: { props: Record<string, any>; emit: (name: string, ...values: unknown[]) => void; mounts: number } = { props: {}, emit: () => {}, mounts: 0 }
  const Panel = Vue.defineComponent({
    props: ['stop', 'channelId', 'readonly'],
    emits: ['update:dirty', 'close', 'select', 'saved'],
    setup(props, { emit }) {
      panel.emit = emit as never
      panel.mounts += 1
      return () => { panel.props = { ...props }; return Vue.h('form') }
    },
  })
  const parts = { boardContent: () => undefined, boardPanel: (name: string) => (['Hours', 'AutoMessage', 'Rule'].includes(name) ? Panel : undefined) }
  const screen = await mountBoard({ ...options, parts })
  const makeDirty = async () => { panel.emit('update:dirty', true); await settle() }
  const pick = (id: number) => screen.set('inbox-board-channel', id)
  return { ...screen, panel, makeDirty, pick }
}
type Screen = Awaited<ReturnType<typeof mount>>
const nodeOf = (screen: Screen, id: string) => screen.board.props.nodes.find((node: { id: string }) => node.id === id)
const ruleOrder = (screen: Screen) => screen.board.props.nodes.map((node: { id: string }) => node.id).filter((id: string) => id.startsWith('rule-'))

describe('the auto-reply board', () => {
  it('draws the first channel with its stored positions', async () => {
    const screen = await mount()
    expect(screen.errors).toEqual([])
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id)).toEqual(['start', 'hours', 'rule-1', 'rule-2', 'distribution', 'general', 'alert', 'autoclose', 'survey'])
    expect(screen.board.props.positions).toEqual({ hours: { x: 5, y: 7 } })
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(1)
  })

  it('a drop writes the position at once and rolls back on error', async () => {
    let refused = false
    const screen = await mount({ refuse: (path, request) => refused && path.endsWith('/layout') && request.method === 'PATCH' })
    screen.board.emit('move', 'rule-2', { x: 40, y: 90 })
    await settle()
    expect(screen.writes()).toEqual([['PATCH', '/board/layout', { nodes: [{ key: null, rule_id: 2, x: 40, y: 90 }] }]])
    expect(screen.board.props.positions).toEqual({ 'hours': { x: 5, y: 7 }, 'rule-2': { x: 40, y: 90 } })

    refused = true
    const seen: unknown[] = []
    screen.board.emit('move', 'hours', { x: 300, y: 99999 })
    for (let tick = 0; tick < 12; tick += 1) { await Vue.nextTick(); seen.push(screen.board.props.positions.hours) }
    await settle()
    // Shown before the answer, inside the bounds the server stores, and taken back with it.
    expect(seen).toContainEqual({ x: 300, y: 20000 })
    expect(screen.board.props.positions).toEqual({ 'hours': { x: 5, y: 7 }, 'rule-2': { x: 40, y: 90 } })
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.moveFailed', description: 'the server said no', color: 'error' })
  })

  it('keeps the newer of two quick drags while the first is still being saved', async () => {
    const screen = await mount()
    const seen: unknown[] = []
    screen.board.emit('move', 'hours', { x: 1, y: 1 })
    screen.board.emit('move', 'general', { x: 2, y: 2 })
    for (let tick = 0; tick < 40; tick += 1) { await Vue.nextTick(); seen.push(screen.board.props.positions.general) }
    await settle()
    const shown = seen.slice(seen.findIndex(Boolean))
    expect(shown.length).toBeGreaterThan(0)
    expect(shown.every(Boolean)).toBe(true)
    expect(screen.board.props.positions).toEqual({ hours: { x: 1, y: 1 }, general: { x: 2, y: 2 } })
  })

  it('arrange clears the stored places and shows the first view again', async () => {
    const screen = await mount()
    await screen.act('arrange')
    expect(screen.writes()).toEqual([['DELETE', '/board/layout']])
    expect(screen.board.props.positions).toEqual({})
    expect(screen.start).toHaveBeenCalledOnce()
  })

  it('arrange shows the first view also when no step was ever moved, and a later drag leaves the view alone', async () => {
    const screen = await mount()
    await screen.act('arrange')
    await screen.act('arrange')
    expect(screen.start).toHaveBeenCalledTimes(2)
    await screen.act('move', 'hours', { x: 1, y: 1 })
    expect(screen.start).toHaveBeenCalledTimes(2)
  })

  it('a port drop sends every rule id, hidden ones included', async () => {
    const screen = await mount()
    expect(ruleOrder(screen)).toEqual(['rule-1', 'rule-2'])
    await screen.act('connect', 'rule-1', 'distribution')
    expect(screen.writes()).toEqual([['POST', '/rules/reorder', { ids: [2, 3, 1] }]])
    expect(ruleOrder(screen)).toEqual(['rule-2', 'rule-1'])
    await screen.act('connect', 'hours', 'rule-1')
    expect(screen.writes().at(-1)).toEqual(['POST', '/rules/reorder', { ids: [1, 2, 3] }])
    // The order it already has.
    await screen.act('connect', 'rule-1', 'rule-2')
    expect(screen.writes()).toHaveLength(2)
  })

  it('a refused reorder refetches the rules and shows the error', async () => {
    const screen = await mount({ refuse: path => path.endsWith('/reorder') })
    // Somebody else deleted a rule while the board was open.
    screen.server.rules = [rule(2), rule(3, 2)]
    await screen.act('connect', 'rule-1', 'distribution')
    expect(screen.requests.filter(([method, path]) => method === 'GET' && path === '/rules')).toHaveLength(2)
    expect(ruleOrder(screen)).toEqual(['rule-2'])
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.reorderFailed', description: 'the server said no', color: 'error' })
  })

  it.each([
    ['a missing rule', '/inbox/rules?node=rule-999.when&q=kept', { q: 'kept' }],
    ['a rule of another channel', '/inbox/rules?channel=1&node=rule-3.when', { channel: '1' }],
    ['a missing team', '/inbox/rules?node=team-9', {}],
    ['an unknown channel', '/inbox/rules?channel=99&node=hours', { node: 'hours' }],
  ])('a link to %s opens no panel for it and cleans the query', async (_name, path, query) => {
    const screen = await mount({ path })
    expect(screen.errors).toEqual([])
    expect(screen.query()).toEqual(query)
    expect(Boolean(screen.byId('panel'))).toBe('node' in query)
    expect(screen.toast).not.toHaveBeenCalled()
  })

  it('a link opens its step, a click opens another, and Back returns', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    expect(screen.panel.props).toEqual({ stop: 'hours', channelId: 1, readonly: false })
    await screen.act('update:selected', 'rule-2.then')
    expect(screen.query()).toEqual({ node: 'rule-2.then' })
    screen.router.back()
    await settle()
    expect(screen.panel.props.stop).toBe('hours')
    await screen.act('update:selected', null)
    expect(screen.query()).toEqual({})
  })

  it('the plus opens one new rule at its place', async () => {
    const screen = await mount()
    await screen.act('add', { from: 'rule-1', to: 'rule-2' })
    expect(screen.query()).toEqual({ node: 'new', after: '1' })
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id).slice(2, 5)).toEqual(['rule-1', 'new', 'rule-2'])
    await screen.act('add', { from: 'hours', to: 'rule-1' })
    expect(screen.query()).toEqual({ node: 'new' })
  })

  it.each([
    ['is gone', '/inbox/rules?node=new&after=99&q=kept', { node: 'new', q: 'kept' }],
    ['belongs to another channel', '/inbox/rules?channel=1&node=new&after=3', { channel: '1', node: 'new' }],
  ])('a draft whose rule %s goes first and its address says so', async (_name, path, query) => {
    const screen = await mount({ path })
    expect(screen.query()).toEqual(query)
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id).slice(1, 4)).toEqual(['hours', 'new', 'rule-1'])
    expect(screen.panel.props.stop).toBe('new')
  })

  it('cleans a place that belongs to no draft', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours&after=1' })
    expect(screen.query()).toEqual({ node: 'hours' })
  })

  it('keeps an unsaved draft whose rule somebody else deletes, and moves it first', async () => {
    const screen = await mount({ path: '/inbox/rules?node=new&after=2' })
    await screen.makeDirty()
    screen.server.rules = [rule(1)]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'rules'] })
    await settle()
    expect(screen.query()).toEqual({ node: 'new' })
    expect(screen.panel.mounts).toBe(1)
    expect(screen.toast).not.toHaveBeenCalled()
    expect(screen.byId('question')).toBeFalsy()
  })

  it('opens the tab a panel asks for, and follows a saved draft to its step and channel without a way back to it', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.act('add', { from: 'rule-1', to: 'rule-2' })
    screen.panel.emit('saved', 'rule-2.then', 1)
    await settle()
    expect(screen.query()).toEqual({ node: 'rule-2.then' })
    screen.panel.emit('select', 'rule-2.after')
    await settle()
    expect(screen.query()).toEqual({ node: 'rule-2.after' })
    screen.router.go(-2)
    await settle()
    expect(screen.query()).toEqual({ node: 'hours' })

    screen.panel.emit('saved', 'rule-3.when', 2)
    await settle()
    expect(screen.query()).toEqual({ node: 'rule-3.when', channel: '2' })
    expect(screen.panel.props).toMatchObject({ stop: 'rule-3.when', channelId: 2 })
  })

  it('with a dirty panel a drag, a port drop, arrange and a channel change ask first', async () => {
    const changes: [string, (screen: Screen) => Promise<void>][] = [
      ['PATCH', screen => screen.act('move', 'general', { x: 1, y: 1 })],
      ['POST', screen => screen.act('connect', 'rule-1', 'distribution')],
      ['DELETE', screen => screen.act('arrange')],
      ['', screen => screen.pick(2)],
    ]
    for (const [method, change] of changes) {
      const screen = await mount({ path: '/inbox/rules?node=hours' })
      await screen.makeDirty()
      await change(screen)
      expect(screen.byId('question'), method).toBeTruthy()
      expect(screen.writes()).toEqual([])
      await screen.answer(false)
      expect(screen.writes()).toEqual([])
      expect(screen.query()).toEqual({ node: 'hours' })
      expect(screen.panel.mounts).toBe(1)

      await change(screen)
      await screen.answer(true)
      // Asked once: the answer also stands for the route guard, and the panel starts again from the saved values.
      expect(screen.byId('question')).toBeFalsy()
      expect(screen.panel.mounts).toBeGreaterThan(1)
      expect(screen.writes().map(([sent]) => sent)).toEqual(method ? [method] : [])
      expect(screen.query()).toEqual(method ? { node: 'hours' } : { node: 'hours', channel: '2' })
    }
  })

  it('a dirty panel asks before another step, and the parts of one rule share the draft', async () => {
    const screen = await mount({ path: '/inbox/rules?node=rule-1.when' })
    await screen.makeDirty()
    await screen.act('update:selected', 'rule-1.then')
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.panel.props.stop).toBe('rule-1.then')
    expect(screen.panel.mounts).toBe(1)

    await screen.act('update:selected', 'hours')
    expect(screen.byId('question')).toBeTruthy()
    expect(screen.panel.props.stop).toBe('rule-1.then')
    await screen.answer(true)
    expect(screen.panel.props.stop).toBe('hours')
    // The draft went with the panel, so nothing asks now.
    await screen.act('update:selected', 'welcome')
    expect(screen.byId('question')).toBeFalsy()

    // Two messages are two drafts, though one step draws them.
    await screen.makeDirty()
    await screen.act('update:selected', 'away')
    expect(screen.byId('question')).toBeTruthy()
  })

  it('an address typed by hand for a part that does not exist asks before it drops the draft', async () => {
    const screen = await mount({ path: '/inbox/rules?node=rule-1.when' })
    await screen.makeDirty()
    const typed = screen.router.push('/inbox/rules?node=rule-1.bogus')
    await settle()
    expect(screen.byId('question')).toBeTruthy()
    await screen.answer(false)
    await typed
    expect(screen.query()).toEqual({ node: 'rule-1.when' })
    expect(screen.panel.mounts).toBe(1)

    void screen.router.push('/inbox/rules?node=rule-1.bogus')
    await settle()
    await screen.answer(true)
    expect(screen.query()).toEqual({})
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.toast).not.toHaveBeenCalled()
  })

  it('a panel that saves and closes in one go is not asked about', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.makeDirty()
    screen.panel.emit('update:dirty', false)
    screen.panel.emit('close')
    await settle()
    expect(screen.byId('question')).toBeFalsy()
    expect(screen.query()).toEqual({})
  })

  it('says so when the step of an unsaved draft is deleted by somebody else', async () => {
    const screen = await mount({ path: '/inbox/rules?node=rule-1.when' })
    await screen.makeDirty()
    screen.server.rules = [rule(2)]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'rules'] })
    await settle()
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.stepGone', color: 'warning' })
    expect(screen.query()).toEqual({})
    expect(screen.byId('question')).toBeFalsy()
  })

  it('a readonly unit is not draggable', async () => {
    const reader = await mount({ writable: false, path: '/inbox/rules?node=hours' })
    expect(reader.board.props.readonly).toBe(true)
    expect(reader.board.props.nodes.every((node: { fixed: boolean }) => node.fixed)).toBe(true)
    expect(reader.panel.props.readonly).toBe(true)

    const settings = await mount({ capabilities: ['inbox.automation.manage'] })
    expect(nodeOf(settings, 'start')).toMatchObject({ state: 'readonly', fixed: true })
    expect(nodeOf(settings, 'hours')).toMatchObject({ state: 'open', fixed: false })
  })

  it('shows a parent the journey of its own channels, and keeps the rules of its branches in the order it sends', async () => {
    const screen = await mount({
      path: '/inbox/rules?channel=7', rules: [rule(1), { ...rule(5), company_id: 2 }, rule(2)],
      prepare: (server) => { server.channels.unshift({ id: 7, company_id: 2, name: 'Branch', kind: 'whatsapp', team: null }) },
    })
    expect((screen.byId('inbox-board-channel')!.props.items as { value: number }[]).map(({ value }) => value)).toEqual([1, 2])
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(1)
    // The address named a channel that is not on this board.
    expect(screen.query()).toEqual({})
    const drawn = (screen.board.props.nodes as { id: string }[]).map(({ id }) => id)
    expect(drawn.filter(id => id.startsWith('rule'))).toEqual(['rule-1', 'rule-2'])
    await screen.act('connect', 'rule-2', 'rule-1')
    expect(screen.writes()).toEqual([['POST', '/rules/reorder', { ids: [5, 2, 1] }]])
  })

  it('keeps the shown channel and the draft when the list comes back in another order', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.makeDirty()
    screen.server.channels = [{ id: 7, company_id: 1, name: 'New', kind: 'whatsapp', team: null }, ...screen.server.channels]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'channels'] })
    await settle()
    expect(screen.byId('inbox-board-channel')!.props.items).toHaveLength(3)
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(1)
    expect(screen.panel.mounts).toBe(1)
    expect(screen.toast).not.toHaveBeenCalled()
    // The draft is still guarded.
    await screen.act('update:selected', 'welcome')
    expect(screen.byId('question')).toBeTruthy()
  })

  it.each(['/inbox/rules?node=hours', '/inbox/rules?channel=1&node=hours'])('says so when the shown channel goes with an unsaved draft (%s)', async (path) => {
    const screen = await mount({ path })
    await screen.makeDirty()
    screen.server.channels = screen.server.channels.slice(1)
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'channels'] })
    await settle()
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'inboxBoard.stepGone', color: 'warning' })
    expect(screen.byId('inbox-board-channel')!.props['model-value']).toBe(2)
    expect(screen.query()).toEqual({ node: 'hours' })
    expect(screen.byId('question')).toBeFalsy()
  })

  it('agreeing to drop a draft for another step is not reported as a loss', async () => {
    const screen = await mount({ path: '/inbox/rules?node=hours' })
    await screen.makeDirty()
    await screen.act('update:selected', 'welcome')
    await screen.answer(true)
    expect(screen.panel.props.stop).toBe('welcome')
    expect(screen.toast).not.toHaveBeenCalled()
  })

  it('a refused move of a rule reads the rules again, so a deleted one goes', async () => {
    const screen = await mount({ refuse: (path, request) => path.endsWith('/layout') && request.method === 'PATCH' })
    screen.server.rules = [rule(2)]
    await screen.act('move', 'hours', { x: 1, y: 1 })
    expect(ruleOrder(screen)).toEqual(['rule-1', 'rule-2'])
    await screen.act('move', 'rule-1', { x: 1, y: 1 })
    expect(ruleOrder(screen)).toEqual(['rule-2'])
  })

  it('a locked step says why and opens nothing', async () => {
    const screen = await mount({ capabilities: ['inbox.settings.manage'] })
    expect(texts(screen.byId('inbox-board-start')!)).toContain('inboxBoard.locked')
    expect(texts(screen.root)).toContain('inboxBoard.noChannel')
    await screen.act('update:selected', 'start')
    expect(screen.query()).toEqual({})
    // It reads neither the rules nor a channel list, which would answer 403.
    expect(screen.requests.map(([, path]) => path).sort()).toEqual(['/board/layout', '/teams'])
    expect(screen.byId('inbox-rule-test')).toBeFalsy()
  })

  it('shows the error of a source it cannot do without, and tries again', async () => {
    let down = true
    const screen = await mount({ refuse: path => down && path.endsWith('/layout') })
    expect(screen.byId('page-state-error')).toBeTruthy()
    down = false
    ;(screen.byId('page-state-error')!.props.onRetry as () => void)()
    await settle()
    expect(screen.byId('flow')).toBeTruthy()
  })
})

describe('a link to a person\'s hours', () => {
  it('member opens the first team that lists the person', async () => {
    const screen = await mount({ path: '/inbox/rules?member=9', prepare: server => { server.teams.push({ id: 5, name: 'Sales', members: [{ id: 9, name: 'Omar' }], assignment_policy: null }) } })
    expect(screen.query()).toEqual({ node: 'team-4', member: '9' })
  })

  it('a person in no team opens distribution', async () => {
    const screen = await mount({ path: '/inbox/rules?member=12' })
    expect(screen.query()).toEqual({ node: 'distribution', member: '12' })
    // With the team module off or only readable nobody's hours are listed, whether or not the step stays.
    for (const closed of [{ off: ['inbox.team'] }, { retained: ['inbox.team'] }]) {
      const without = await mount({ path: '/inbox/rules?member=12', ...closed })
      expect(without.query()).toEqual({})
    }
  })

  it('choosing another step drops member from the address', async () => {
    const screen = await mount({ path: '/inbox/rules?member=9' })
    screen.board.emit('update:selected', 'hours')
    await settle()
    expect(screen.query()).toEqual({ node: 'hours' })
  })
})

import { describe, expect, it } from 'vitest'
import { findNodes, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { HOURS, mountBoard, rule, settle, texts, type BoardOptions, type Screen } from './boardHarness'

const open = (options: BoardOptions = {}) => mountBoard({ rules: [rule(1)], ...options })
const at = (node: string, options: BoardOptions = {}, channel?: number) =>
  open({ path: `/inbox/rules?${channel ? `channel=${channel}&` : ''}node=${node}`, ...options })
const text = (screen: Screen, id: string) => texts(screen.byId(id)!)
const save = async (screen: Screen) => { (screen.byId('inbox-board-panel')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }
const savable = (screen: Screen) => screen.byId('inbox-board-panel-save')!.props.disabled === false
/** The content an editor of a message holds, which the reader changes in place. */
const content = (screen: Screen) => findNodes(screen.root, node => node.type === 'InboxAutoContentEditor')[0]!
const draftOf = (node: HostNode) => (node.props.modelValue ?? node.props['model-value']) as { mode: string; body: string; interactive: Record<string, unknown> }
const type = async (screen: Screen, body: string) => { draftOf(content(screen)).body = body; await settle() }

describe('working hours and the automatic messages on the board', () => {
  it('the node shows the week summary and the two parts with their conditions', async () => {
    const screen = await open()
    expect(screen.errors).toEqual([])
    const node = text(screen, 'inbox-board-hours')
    expect(node).toContain('weekdays.6 – inbox.automation.hours.weekdays.3')
    expect(node).toContain('09:00–17:00')
    expect(node).not.toContain('weekdays.4')
    expect(text(screen, 'inbox-board-welcome')).toContain('inboxBoard.hours.welcome.new')
    expect(text(screen, 'inbox-board-welcome')).toContain('inboxBoard.hours.on')
    expect(text(screen, 'inbox-board-welcome')).toContain('Welcome')
    expect(text(screen, 'inbox-board-away')).toContain('inboxBoard.hours.away 12')
    expect(text(screen, 'inbox-board-away')).toContain('inboxBoard.hours.off')
    expect(['hours', 'welcome', 'away'].map(id => screen.byId(`inbox-board-${id}`) && findNodes(screen.root, node => node.props['data-stop'] === id).length)).toEqual([1, 1, 1])
  })

  it('says when a returning customer is greeted, and that the inbox is always open with no range', async () => {
    const screen = await open({ prepare: (server) => { server.hours = { ...HOURS, days: [] }; server.automation[1]!.welcome.idle_days = 30 } })
    expect(text(screen, 'inbox-board-hours')).toContain('inbox.automation.hours.alwaysOpen')
    expect(text(screen, 'inbox-board-welcome')).toContain('inboxBoard.hours.welcome.returning 30')
  })

  it('offers the end of the day as a closing time, not as an opening one', async () => {
    const screen = await at('hours')
    const closing = (label: string) => findNodes(screen.root, node => node.type === 'SharedTimeSelect' && String(node.props['aria-label']).startsWith(`inbox.automation.hours.${label}`)).map(node => node.props.closing)
    expect(closing('from').length).toBeGreaterThan(0)
    expect(closing('from').every(value => value === undefined)).toBe(true)
    expect(closing('to').every(value => value === '' || value === true)).toBe(true)
    expect(closing('to')).toHaveLength(closing('from').length)
  })

  it('welcome and away each save only their own block of the channel\'s automation', async () => {
    const screen = await at('welcome')
    await type(screen, 'Hello')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/channels/1/automation', { welcome: { enabled: true, idle_days: 0, content: { body: 'Hello' } } }]])
    expect(screen.toast).toHaveBeenCalledWith({ title: 'inbox.settings.saved', color: 'success' })
    expect(savable(screen)).toBe(false)
    expect(text(screen, 'inbox-board-welcome')).toContain('Hello')

    screen.board.emit('update:selected', 'away')
    await settle()
    await screen.set('inbox-away-enabled', true)
    await type(screen, 'Later')
    await screen.set('inbox-away-repeat', 4)
    await save(screen)
    expect(screen.writes().at(-1)).toEqual(['PATCH', '/channels/1/automation', { away: { enabled: true, repeat_hours: 4, content: { body: 'Later' } } }])
    expect(screen.errors).toEqual([])
  })

  it('an enabled message without content cannot be saved', async () => {
    const screen = await at('away')
    await screen.set('inbox-away-enabled', true)
    expect(savable(screen)).toBe(false)
    expect(text(screen, 'inbox-board-panel')).toContain('inbox.automation.contentRequired')
    await save(screen)
    expect(screen.writes()).toEqual([])
    await type(screen, 'Later')
    expect(savable(screen)).toBe(true)
  })

  it('Cancel drops the draft and closes the panel', async () => {
    const screen = await at('welcome')
    await type(screen, 'Changed')
    await screen.click('inbox-board-panel-cancel')
    expect(screen.query()).toEqual({})
    expect([screen.byId('question'), screen.writes()]).toEqual([undefined, []])
  })

  it('on a TikTok channel welcome is not drawn, and saving away leaves the stored welcome alone', async () => {
    const screen = await at('away', {}, 2)
    expect(screen.byId('inbox-board-welcome')).toBeUndefined()
    expect(screen.byId('inbox-board-away')).toBeDefined()
    await screen.set('inbox-away-enabled', true)
    await type(screen, 'Later')
    await save(screen)
    // Sending the welcome back would push it to TikTok again, which puts it back in review.
    expect(screen.writes()).toEqual([['PATCH', '/channels/2/automation', { away: { enabled: true, repeat_hours: 12, content: { body: 'Later' } } }]])

    const linked = await at('welcome', {}, 2)
    expect(linked.query()).toEqual({ channel: '2' })
    expect(linked.byId('inbox-board-panel')).toBeUndefined()
  })

  it('opens no other channel\'s settings for a link to a channel the board does not offer', async () => {
    for (const node of ['welcome', 'away', 'survey', 'start']) {
      const screen = await at(node, { off: ['inbox.tiktok'] }, 2)
      expect(screen.query(), node).toEqual({})
      expect(screen.byId('inbox-board-panel'), node).toBeUndefined()
      expect((screen.byId('inbox-board-channel')!.props.items as { value: number }[]).map(({ value }) => value)).toEqual([1])
    }
    // The company hours belong to no channel.
    const hours = await at('hours', { off: ['inbox.tiktok'] }, 2)
    expect(hours.query()).toEqual({ node: 'hours' })
    expect(hours.byId('inbox-board-panel')).toBeDefined()
  })

  it('changes nothing of the hours and the messages for a demo tenant, as their settings pages did', async () => {
    for (const node of ['hours', 'welcome', 'away', 'survey']) {
      const screen = await at(node, { demo: true })
      expect(screen.byId('inbox-board-panel'), node).toBeDefined()
      expect(screen.byId('inbox-board-panel-save'), node).toBeUndefined()
    }
    // The rules were on the application's own page already.
    expect((await at('rule-1.when', { demo: true })).byId('inbox-board-panel-save')).toBeDefined()
  })

  it('without a channel the two parts and the survey are not drawn', async () => {
    const screen = await open({ capabilities: ['inbox.settings.manage'] })
    expect(screen.board.props.nodes.map((node: { id: string }) => node.id)).toContain('hours')
    for (const id of ['welcome', 'away', 'survey']) expect(screen.byId(`inbox-board-${id}`), id).toBeUndefined()
    expect(text(screen, 'inbox-board-hours')).toContain('09:00–17:00')
  })

  it('the survey panel saves the question and three labels', async () => {
    const screen = await at('survey')
    await screen.set('inbox-csat-enabled', true)
    await screen.set('inbox-csat-question', ' Happy? ')
    await screen.set('inbox-csat-good', 'Yes')
    await screen.set('inbox-csat-neutral', 'So so')
    await screen.set('inbox-csat-bad', 'No')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/channels/1/automation', { csat: { enabled: true, question: 'Happy?', good: 'Yes', neutral: 'So so', bad: 'No' } }]])
    const node = text(screen, 'inbox-board-survey')
    for (const words of ['Happy?', 'Yes', 'So so', 'No']) expect(node).toContain(words)
    await screen.set('inbox-csat-bad', '  ')
    expect(savable(screen)).toBe(false)
    expect(text(screen, 'inbox-board-panel')).toContain('inbox.automation.invalid')
  })

  it('holds a TikTok survey question to its card title, which WhatsApp does not have', async () => {
    const question = 'q'.repeat(45)
    for (const [channel, allowed] of [[2, false], [1, true]] as const) {
      const screen = await at('survey', {}, channel)
      await screen.set('inbox-csat-enabled', true)
      await screen.set('inbox-csat-question', question)
      expect(savable(screen), String(channel)).toBe(allowed)
      expect(Boolean(screen.byId('inbox-csat-too-long'))).toBe(!allowed)
    }
  })

  it('keeps an unsupported Twilio message for correction and saves it once it fits', async () => {
    const twilio = { provider: 'twilio', has_meta: false } as const
    const screen = await at('welcome', { prepare: (server) => { Object.assign(server.automation[1]!, twilio) } })
    const long = 'س'.repeat(1601)
    await type(screen, long)
    expect(savable(screen)).toBe(false)
    expect(draftOf(content(screen)).body).toBe(long)
    await type(screen, 'أهلًا')
    expect(savable(screen)).toBe(true)
    Object.assign(draftOf(content(screen)), { mode: 'interactive' })
    Object.assign(draftOf(content(screen)).interactive, { header: 'عنوان', body: 'اختر', buttons: ['حجز'] })
    await settle()
    expect(savable(screen)).toBe(false)
    draftOf(content(screen)).interactive.header = ''
    await settle()
    await save(screen)
    expect(screen.writes()[0]![2]).toMatchObject({ welcome: { content: { interactive: { type: 'buttons', header: null } } } })
  })

  it('disables a stored Twilio message while keeping its content', async () => {
    const body = 'س'.repeat(1601)
    const screen = await at('welcome', {
      prepare: (server) => { Object.assign(server.automation[1]!, { provider: 'twilio', has_meta: false, welcome: { enabled: true, idle_days: 0, content: { body } } }) },
    })
    await screen.set('inbox-welcome-enabled', false)
    await save(screen)
    expect(screen.writes()[0]![2]).toEqual({ welcome: { enabled: false, idle_days: 0, content: { body } } })
  })

  it('a settings manager edits company hours and sees the messages locked', async () => {
    const capabilities = ['inbox.settings.manage', 'inbox.channels.manage']
    const screen = await at('hours', { capabilities })
    expect(screen.errors).toEqual([])
    for (const id of ['welcome', 'away']) {
      expect(text(screen, `inbox-board-${id}`), id).toContain('inboxBoard.locked')
      expect(screen.byId(`inbox-board-${id}`)!.props['data-stop']).toBeUndefined()
    }
    expect(screen.requests.some(([, path]) => path.endsWith('/automation'))).toBe(false)
    expect(savable(screen)).toBe(false)
    await screen.set('inbox-hours-timezone', 'UTC')
    await save(screen)
    expect(screen.writes()).toEqual([['PUT', '/working-hours', { ...HOURS, timezone: 'UTC', days: [...HOURS.days].sort((a, b) => a.weekday - b.weekday) }]])
  })

  it('shows the hours and the messages to a tenant that can only read, and offers no change', async () => {
    for (const node of ['hours', 'welcome', 'survey']) {
      const screen = await at(node, { writable: false })
      expect(screen.byId('inbox-board-panel'), node).toBeDefined()
      expect(screen.byId('inbox-board-panel-save'), node).toBeUndefined()
    }
  })

  it('lights the message a tried text would get', async () => {
    const screen = await open()
    const lit = (id: string) => screen.byId(`inbox-board-${id}`)!.props['data-lit']
    for (const [kind, other] of [['welcome', 'away'], ['away', 'welcome']] as const) {
      screen.server.tried = { inside_hours: kind === 'welcome', auto_message: kind, rules: [] }
      await screen.set('inbox-rule-test-text', kind)
      ;(screen.byId('inbox-rule-test')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} })
      await settle()
      expect([screen.board.props.highlighted.includes(kind), lit(kind), lit(other)], kind).toEqual([true, true, false])
    }
  })
})

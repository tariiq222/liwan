import { describe, expect, it } from 'vitest'
import { FORM, mountBoard, rule, settle, texts, type BoardOptions, type Screen } from './boardHarness'

const open = (options: BoardOptions = {}) => mountBoard({ rules: [rule(1), rule(2, null, { team: { id: 4, name: 'Reception' } }), rule(3, 2)], ...options })
const run = async (screen: Screen) => { (screen.byId('inbox-rule-test')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }
const sent = (screen: Screen) => screen.writes().at(-1)

describe('trying a message on the board', () => {
  it('keeps the three modes', async () => {
    const screen = await open()
    expect(screen.errors).toEqual([])
    expect((screen.byId('inbox-rule-test-mode')!.props.items as { value: string }[]).map(({ value }) => value)).toEqual(['text', 'flow', 'option'])
    await screen.set('inbox-rule-test-text', ' hello ')
    await run(screen)
    expect(sent(screen)).toEqual(['POST', '/rules/test', { channel_id: 1, text: 'hello', option_id: null, flow_id: null, at: null }])

    await screen.set('inbox-rule-test-mode', 'option')
    await screen.set('inbox-rule-test-option', 'btn_1')
    await run(screen)
    expect(sent(screen)![2]).toEqual({ channel_id: 1, text: null, option_id: 'btn_1', flow_id: null, at: null })

    await screen.set('inbox-rule-test-mode', 'flow')
    await screen.set('inbox-rule-test-flow', FORM.id)
    await run(screen)
    expect(sent(screen)![2]).toEqual({ channel_id: 1, text: null, option_id: null, flow_id: 6, at: null })
    await screen.set('inbox-rule-test-answer-service', 'o1')
    await screen.set('inbox-rule-test-answer-topics', ['o1'])
    await screen.set('inbox-rule-test-answer-consent', 'true')
    await screen.set('inbox-rule-test-answer-day', '2026-11-05')
    await screen.set('inbox-rule-test-answer-city', '  Riyadh ')
    await run(screen)
    expect(sent(screen)![2].flow_answers).toEqual({ service: 'o1', topics: ['o1'], consent: true, day: '2026-11-05', city: 'Riyadh' })
    // The answers belong to the form.
    await screen.set('inbox-rule-test-flow', 7)
    await run(screen)
    expect(sent(screen)![2]).toMatchObject({ flow_id: 7 })
    expect(sent(screen)![2]).not.toHaveProperty('flow_answers')
  })

  it.each([
    ['while the forms module is off', { retained: ['inbox.flows'] }],
    ['on a TikTok channel, which carries none', { path: '/inbox/rules?channel=2' }],
  ])('offers no form %s', async (_name, options) => {
    const screen = await open(options)
    expect((screen.byId('inbox-rule-test-mode')!.props.items as { value: string }[]).map(({ value }) => value)).toEqual(['text', 'option'])
  })

  it('goes back to a text when the channel picked next carries no form', async () => {
    const screen = await open()
    await screen.set('inbox-rule-test-mode', 'flow')
    await screen.set('inbox-board-channel', 2)
    expect(screen.valueOf('inbox-rule-test-mode')).toBe('text')
    expect(screen.byId('inbox-rule-test-text')).toBeTruthy()
  })

  it('sends the board\'s channel, and "at" as null by default or the picked moment in UTC', async () => {
    const screen = await open({ path: '/inbox/rules?channel=2' })
    await run(screen)
    expect(sent(screen)![2]).toMatchObject({ channel_id: 2, at: null })
    await screen.set('inbox-rule-test-at', '2026-12-30T21:15')
    await run(screen)
    expect(sent(screen)![2].at).toBe(new Date('2026-12-30T21:15').toISOString().replace('.000Z', 'Z'))
    await screen.set('inbox-board-channel', 1)
    await run(screen)
    expect(sent(screen)![2].channel_id).toBe(1)
  })

  it('is off without a channel', async () => {
    const screen = await open({ refuse: () => undefined, path: '/inbox/rules' })
    screen.server.channels = []
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'channels'] })
    await settle()
    for (const control of ['inbox-rule-test-run', 'inbox-rule-test-text', 'inbox-rule-test-at', 'inbox-rule-test-mode']) expect(screen.byId(control)!.props.disabled, control).toBe(true)
    await run(screen)
    expect(screen.writes()).toEqual([])
  })

  it('lights the steps of the result until it is cleared, the channel changes or the rules do', async () => {
    const screen = await open()
    const lit = () => screen.board.props.highlighted
    expect(lit()).toBeNull()
    screen.server.tried = { inside_hours: false, auto_message: 'away', rules: [{ id: 1, name: 'rule 1' }] }
    await run(screen)
    expect(lit()).toEqual(['start', 'hours', 'away', 'rule-1', 'distribution', 'general'])
    expect(texts(screen.byId('inbox-rule-test-rules')!)).toContain('rule 1')
    await screen.click('inbox-rule-test-clear')
    expect(lit()).toBeNull()
    expect(screen.byId('inbox-rule-test-result')).toBeFalsy()

    screen.server.tried = { inside_hours: true, auto_message: null, rules: [{ id: 2, name: 'rule 2' }] }
    await run(screen)
    expect(lit()).toEqual(['start', 'hours', 'rule-2'])
    await screen.set('inbox-board-channel', 2)
    expect(lit()).toBeNull()

    await run(screen)
    expect(lit()).not.toBeNull()
    screen.server.rules = [rule(1)]
    await screen.queries.invalidateQueries({ queryKey: ['inbox', 'rules'] })
    await settle()
    expect(lit()).toBeNull()
  })

  it('lights the general inbox after a rule whose team is not in force', async () => {
    const screen = await open({ retained: ['inbox.team'] })
    screen.server.tried = { inside_hours: true, auto_message: null, rules: [{ id: 2, name: 'rule 2' }] }
    await run(screen)
    expect(screen.board.props.highlighted).toEqual(['start', 'hours', 'rule-2', 'distribution', 'general'])
  })

  it('tells a refusal', async () => {
    const screen = await open({ refuse: path => path === '/rules/test' })
    await run(screen)
    expect(screen.toast).toHaveBeenCalledExactlyOnceWith({ title: 'the server said no', color: 'error' })
    expect(screen.board.props.highlighted).toBeNull()
  })

  it.each([
    ['without the right to manage the rules', { capabilities: ['inbox.settings.manage', 'inbox.channels.manage'] }],
    ['with automation off', { off: ['inbox.automation'] }],
  ])('is not drawn %s', async (_name, options) => {
    const screen = await open(options)
    expect(screen.byId('flow')).toBeTruthy()
    expect(screen.byId('inbox-rule-test')).toBeFalsy()
  })
})

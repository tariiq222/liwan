import { describe, expect, it } from 'vitest'
import { findNodes } from '@liwan/ui/test/helpers/hostRenderer'
import { MANAGE, mountBoard, settle, texts, type BoardOptions, type Screen } from './boardHarness'

const open = (options: BoardOptions = {}) => mountBoard({ rules: [], ...options })
const save = async (screen: Screen) => { (screen.byId('inbox-board-panel')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }
const unit = (screen: Screen, id: string) => screen.board.props.nodes.find((node: { id: string }) => node.id === id)
const text = (screen: Screen, id: string) => texts(screen.byId(id)!)

const CRM: BoardOptions = { extra: ['crm.enabled'], capabilities: [...MANAGE, 'crm.settings.manage'] }
const opportunity = (options: BoardOptions = {}) => open({ path: '/inbox/rules?node=opportunity', ...CRM, ...options })

describe('the opportunity step', () => {
  it('is absent without crm.enabled and locked without both capabilities', async () => {
    expect(unit(await open(), 'opportunity')).toBeUndefined()
    for (const capabilities of [MANAGE, ['inbox.automation.manage', 'crm.settings.manage']]) {
      const screen = await opportunity({ capabilities })
      expect(unit(screen, 'opportunity').state).toBe('locked')
      expect(screen.byId('panel')).toBeUndefined()
      expect(screen.requests.filter(([, path]) => path.endsWith('/crm-settings'))).toEqual([])
    }
  })

  it('keeps the mode as a draft that Save writes, not the change', async () => {
    const screen = await opportunity()
    expect(screen.errors).toEqual([])
    expect(screen.valueOf('inbox-opportunity-mode')).toBe('manual')
    await screen.set('inbox-opportunity-mode', 'auto_first_message')
    expect(screen.writes()).toEqual([])
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/channels/1/crm-settings', { opportunity_mode: 'auto_first_message' }]])
    expect(text(screen, 'inbox-board-opportunity')).toContain('inbox.opportunity.mode.auto_first_message')
  })

  it.each([{ demo: true }, { writable: false }])('is shown and not changed for %o', async (options) => {
    const screen = await opportunity(options)
    expect(screen.byId('inbox-opportunity-mode')!.props.disabled).toBe(true)
    expect(screen.byId('inbox-board-panel-save')).toBeUndefined()
  })

  it('can still be dragged in a demo tenant', async () => {
    expect(unit(await open({ ...CRM, demo: true }), 'opportunity').fixed).toBe(false)
  })
})

const tiktok = (options: BoardOptions = {}) => open({ path: '/inbox/rules?channel=2&node=tiktok', ...options })
const form = async (screen: Screen, id: string) => { (screen.byId(id)!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }

describe('the TikTok step', () => {
  it('is absent for a WhatsApp channel and when inbox.tiktok is off', async () => {
    expect(unit(await open(), 'tiktok')).toBeUndefined()
    const off = await tiktok({ off: ['inbox.tiktok'] })
    expect(unit(off, 'tiktok')).toBeUndefined()
  })

  it('lists questions and prompts, each with its on/off and its own save', async () => {
    const screen = await tiktok()
    expect(screen.errors).toEqual([])
    expect(screen.valueOf('inbox-tiktok-question-enabled')).toBe(true)
    expect(screen.valueOf('inbox-tiktok-prompt-enabled')).toBe(false)
    expect(text(screen, 'inbox-tiktok-shortcuts')).toContain('Where?')
    await screen.set('inbox-tiktok-prompt-enabled', true)
    await screen.click('inbox-tiktok-question-add')
    await screen.set('inbox-tiktok-question-question', 'When?')
    await screen.set('inbox-tiktok-question-answer', 'Daily')
    await form(screen, 'inbox-tiktok-question-form')
    expect(screen.writes()).toEqual([
      ['POST', '/channels/2/tiktok/shortcuts/enable', { kind: 'prompt', enabled: true }],
      ['POST', '/channels/2/tiktok/shortcuts', { kind: 'question', question: 'When?', answer: 'Daily', sequence: 2 }],
    ])
  })

  it('offers 3 questions and 6 prompts at most', async () => {
    const screen = await tiktok({ prepare: (server) => {
      server.shortcuts = [1, 2, 3].map(id => ({ ...server.shortcuts[0]!, id }))
        .concat([4, 5, 6, 7, 8, 9].map(id => ({ ...server.shortcuts[1]!, id })))
    } })
    expect(screen.byId('inbox-tiktok-question-add')!.props.disabled).toBe(true)
    expect(screen.byId('inbox-tiktok-prompt-add')!.props.disabled).toBe(true)
  })

  it('asks before dropping an item being typed', async () => {
    const screen = await tiktok()
    await screen.click('inbox-tiktok-question-add')
    await screen.set('inbox-tiktok-question-question', 'When?')
    await screen.act('update:selected', null)
    expect(screen.byId('question')).toBeDefined()
  })

  it('saves the welcome TikTok shows when a chat opens as its own block, a text of 250 characters at most', async () => {
    const screen = await tiktok()
    await screen.set('inbox-welcome-enabled', true)
    const editor = () => screen.byId('inbox-tiktok-welcome')!
    expect(text(screen, 'inbox-tiktok-welcome')).toContain('inboxBoard.tiktok.welcomeTitle')
    const draft = findNodes(editor(), node => node.type === 'InboxAutoContentEditor')[0]!
    expect([draft.props.allowed, draft.props['text-max'] ?? draft.props.textMax]).toEqual([['text'], 250])
    const type = async (body: string) => {
      (draft.props['onUpdate:modelValue'] as (value: unknown) => void)({ ...(draft.props.modelValue as object), body })
      await settle()
    }
    await type('x'.repeat(251))
    expect(screen.byId('inbox-board-panel-save')!.props.disabled).toBe(true)
    await type('Hello')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/channels/2/automation', { welcome: { enabled: true, idle_days: 0, content: { body: 'Hello' } } }]])
  })

  it('opens each half to its own manager', async () => {
    const channels = await tiktok({ capabilities: ['inbox.channels.manage'] })
    expect(channels.byId('inbox-welcome-enabled')).toBeUndefined()
    expect(channels.byId('inbox-tiktok-question-add')).toBeDefined()
    expect(channels.requests.filter(([, path]) => path.endsWith('/automation'))).toEqual([])
    const automation = await tiktok({ capabilities: ['inbox.automation.manage'] })
    expect(automation.byId('inbox-welcome-enabled')).toBeDefined()
    expect(automation.byId('inbox-tiktok-shortcuts')).toBeUndefined()
    expect(automation.requests.filter(([, path]) => path.includes('/tiktok/'))).toEqual([])
  })

  it('edits no welcome with automation off', async () => {
    const screen = await tiktok({ off: ['inbox.automation'] })
    expect(screen.byId('inbox-welcome-enabled')).toBeUndefined()
    expect(screen.byId('inbox-tiktok-question-add')).toBeDefined()
  })

  it.each([{ demo: true }, { writable: false }])('is shown and not changed for %o', async (options) => {
    const screen = await tiktok(options)
    expect(screen.byId('inbox-welcome-enabled')!.props.disabled).toBe(true)
    expect(screen.byId('inbox-board-panel-save')).toBeUndefined()
    expect(screen.byId('inbox-tiktok-question-add')).toBeUndefined()
    expect(screen.byId('inbox-tiktok-question-enabled')!.props.disabled).toBe(true)
  })
})

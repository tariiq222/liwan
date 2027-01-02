import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import { renderGated } from '../../../../utils/__tests__/renderGated'
import { mountBoard, settle, texts, type BoardOptions, type Screen } from './boardHarness'

const open = (options: BoardOptions = {}) => mountBoard({ rules: [], ...options })
const at = (node: string, options: BoardOptions = {}) => open({ path: `/inbox/rules?node=${node}`, ...options })
const save = async (screen: Screen) => { (screen.byId('inbox-board-panel')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }
const savable = (screen: Screen) => screen.byId('inbox-board-panel-save')!.props.disabled === false
const text = (screen: Screen, id: string) => texts(screen.byId(id)!)
const unit = (screen: Screen, id: string) => screen.board.props.nodes.find((node: { id: string }) => node.id === id)

const STEPS = [
  { node: 'alert', field: 'first_response_alert_minutes', control: 'inbox-alert-minutes', stored: 0, zero: 'inboxBoard.alert.off', set: 'inboxBoard.alert.after 15' },
  { node: 'autoclose', field: 'auto_close_hours', control: 'inbox-autoclose-hours', stored: 72, zero: 'inboxBoard.autoclose.never', set: 'inboxBoard.autoclose.after 15' },
] as const

describe.each(STEPS)('the $node step', ({ node, field, control, stored, zero, set }) => {
  it(`saves ${field} alone and shows 0 as off`, async () => {
    const screen = await at(node)
    expect(screen.errors).toEqual([])
    expect(screen.valueOf(control)).toBe(stored)
    expect(savable(screen)).toBe(false)
    await screen.set(control, 15)
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/api/v1/settings/inbox', { [field]: 15 }]])
    expect(text(screen, `inbox-board-${node}`)).toContain(set)
    await screen.set(control, 0)
    await save(screen)
    expect(text(screen, `inbox-board-${node}`)).toContain(zero)
  })

  it('does not save an empty or too large number', async () => {
    const screen = await at(node)
    for (const value of [null, 100000, 1.5]) {
      await screen.set(control, value)
      expect(savable(screen), String(value)).toBe(false)
    }
  })

  // Neither is an approval setting, so the server takes them from support; what it keeps from support is never sent.
  it('honours the support approval lock, which fences neither of them', async () => {
    const screen = await at(node, { support: true })
    await screen.set(control, 5)
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/api/v1/settings/inbox', { [field]: 5 }]])
  })

  it.each([{ demo: true }, { writable: false }, { capabilities: ['inbox.automation.manage'] }])('changes nothing for %o', async (options) => {
    const screen = await at(node, options)
    if (unit(screen, node).state === 'locked') expect(screen.byId(control)).toBeUndefined()
    else {
      expect(screen.byId('inbox-board-panel-save')).toBeUndefined()
      expect(screen.byId(control)!.props.disabled).toBe(true)
    }
    expect(screen.writes()).toEqual([])
  })

  it('can still be dragged in a demo tenant', async () => {
    expect(unit(await open({ demo: true }), node).fixed).toBe(false)
  })
})

it('draws no alert step with automation off', async () => {
  const screen = await open({ off: ['inbox.automation'] })
  expect(unit(screen, 'alert')).toBeUndefined()
  expect(unit(screen, 'autoclose')).toBeDefined()
})

it('the policy card no longer renders the four moved fields', async () => {
  const card = await renderGated({
    file: 'components/inbox/InboxPolicyCard.vue', props: { canEdit: true },
    hooks: {
      useSettingsForm: () => ({ draft: Vue.ref({}), state: Vue.ref({}), save: () => {}, revert: () => {}, reload: () => {} }),
      useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
    },
  }, true)
  expect(card.control('inbox-retention')).toHaveLength(1)
  for (const gone of ['inbox-assignment', 'inbox-unavailable-release', 'inbox-auto-close', 'inbox-first-response']) expect(card.control(gone), gone).toEqual([])
})

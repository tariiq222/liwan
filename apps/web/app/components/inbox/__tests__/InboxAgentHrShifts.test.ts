import { describe, expect, it } from 'vitest'
import { findNodes } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../composables/useApi'
import { MANAGE, hrSource, mountBoard, settle, shiftRequest, texts, type BoardOptions, type Screen } from '../board/__tests__/boardHarness'

// The card of an agent whose working time HR owns, opened where the board opens a person's hours.
const HR = ['hr.enabled', 'hr.shifts']
const owned = (request: Parameters<typeof hrSource>[0] = null): BoardOptions['prepare'] => (server) => {
  server.hr[8] = hrSource(request)
  server.settings.agent_shifts_enabled = true
}
async function openCard(options: BoardOptions = {}) {
  const screen = await mountBoard({ path: '/inbox/rules?node=team-4', rules: [], capabilities: MANAGE, extra: HR, prepare: owned(), ...options })
  await screen.click('inbox-team-member-8')
  return screen
}
const card = (screen: Screen) => texts(screen.byId('inbox-agent-hr-shifts')!)
const disabled = (screen: Screen, id: string) => Boolean(screen.byId(id)!.props.disabled)
const write = async (screen: Screen) => {
  await screen.set('inbox-shift-request-from', '2026-11-08')
  await screen.set('inbox-shift-request-note', ' Mornings ')
}
const sourceReads = (screen: Screen) => screen.requests.filter(([, path]) => path === '/agents/8/shift-source')

describe('InboxAgentHrShifts', () => {
  it('an HR-owned agent gets seven read-only days and the request control', async () => {
    const screen = await openCard()
    expect(screen.errors).toEqual([])
    const days = findNodes(screen.byId('inbox-agent-hr-shifts')!, node => node.type === 'li')
    expect(days).toHaveLength(7)
    expect(texts(days[0]!)).toContain('inbox.automation.hours.weekdays.6')
    expect(texts(days[0]!)).toContain('09:00')
    expect(texts(days[1]!)).toContain('inboxBoard.team.hrHours.off')
    expect(card(screen)).toContain('inboxBoard.team.hrHours.managed')
    expect(screen.byId('inbox-shift-request-send')).toBeDefined()
  })

  it('a pending request shows its state and a rejected one its reason', async () => {
    const pending = await openCard({ prepare: owned(shiftRequest()) })
    expect(card(pending)).toContain('inboxBoard.team.hrHours.state.pending')
    expect(pending.byId('inbox-shift-request-send')).toBeUndefined()
    const rejected = await openCard({ prepare: owned(shiftRequest({ state: 'rejected', rejection_reason: 'no cover', can_withdraw: false })) })
    expect(card(rejected)).toContain('inboxBoard.team.hrHours.state.rejected no cover')
    expect(rejected.byId('inbox-shift-request-send')).toBeDefined()
    expect(rejected.byId('inbox-shift-request-withdraw')).toBeUndefined()
  })

  it('send is off until a start date and a note are given', async () => {
    const screen = await openCard()
    expect(disabled(screen, 'inbox-shift-request-send')).toBe(true)
    await screen.set('inbox-shift-request-from', '2026-11-08')
    expect(disabled(screen, 'inbox-shift-request-send')).toBe(true)
    await screen.set('inbox-shift-request-note', '   ')
    expect(disabled(screen, 'inbox-shift-request-send')).toBe(true)
    await write(screen)
    expect(disabled(screen, 'inbox-shift-request-send')).toBe(false)
    expect(screen.byId('inbox-shift-request-to')!.props['min-value']).toBe('2026-11-08')
    await screen.set('inbox-shift-request-to', '2026-11-07')
    expect(disabled(screen, 'inbox-shift-request-send')).toBe(true)
    await screen.set('inbox-shift-request-to', null)
    await screen.click('inbox-shift-request-send')
    expect(screen.writes()).toEqual([['POST', '/agents/8/shift-requests', { date_start: '2026-11-08', note: 'Mornings' }]])
    expect(card(screen)).toContain('inboxBoard.team.hrHours.state.pending')
  })

  it('a pending request offers withdraw only with can_withdraw and write access', async () => {
    const prepare = owned(shiftRequest())
    expect((await openCard({ prepare })).byId('inbox-shift-request-withdraw')).toBeDefined()
    expect((await openCard({ prepare: owned(shiftRequest({ can_withdraw: false })) })).byId('inbox-shift-request-withdraw')).toBeUndefined()
    expect((await openCard({ prepare, retained: ['hr.shifts'] })).byId('inbox-shift-request-withdraw')).toBeUndefined()
  })

  it('after a withdrawal the form returns', async () => {
    const screen = await openCard({ prepare: owned(shiftRequest()) })
    await screen.click('inbox-shift-request-withdraw')
    expect(screen.writes()).toEqual([['POST', '/agents/8/shift-requests/31/withdraw']])
    expect(card(screen)).toContain('inboxBoard.team.hrHours.state.withdrawn')
    expect(screen.byId('inbox-shift-request-send')).toBeDefined()
  })

  it('a 409 shift_request_pending shows the waiting text and reads the source again', async () => {
    const screen = await openCard({ refuse: (_path, { method }) => method === 'POST' && new ApiError(409, 'shift_request_pending', 'waiting') })
    await write(screen)
    await screen.click('inbox-shift-request-send')
    expect(texts(screen.byId('inbox-shift-request-error')!)).toContain('inboxBoard.team.hrHours.pendingElsewhere')
    expect(sourceReads(screen)).toHaveLength(2)
  })

  it('with read-only features the week shows and nothing is offered', async () => {
    // Not `inbox.team`: while it is read-only the board draws no team and no distribution step at all.
    for (const feature of ['inbox.enabled', 'hr.enabled', 'hr.shifts']) {
      const screen = await openCard({ retained: [feature], prepare: owned(shiftRequest({ state: 'applied', can_withdraw: false })) })
      expect(findNodes(screen.byId('inbox-agent-hr-shifts')!, node => node.type === 'li')).toHaveLength(7)
      expect(screen.byId('inbox-shift-request-send'), feature).toBeUndefined()
    }
  })

  it('vendor support is shown the week and no form', async () => {
    const screen = await openCard({ prepare: (server) => { owned()!(server); server.hr[8]!.can_request = false } })
    expect(findNodes(screen.byId('inbox-agent-hr-shifts')!, node => node.type === 'li')).toHaveLength(7)
    expect(screen.byId('inbox-shift-request-send')).toBeUndefined()
  })

  it('the caller\'s request shows with its withdraw once HR no longer owns the person', async () => {
    const screen = await openCard({ prepare: (server) => {
      server.hr[8] = { managed_by: 'inbox', week: [], request: shiftRequest(), can_request: false }
      server.settings.agent_shifts_enabled = true
    } })
    expect(card(screen)).toContain('inboxBoard.team.hrHours.state.pending')
    expect(card(screen)).not.toContain('inboxBoard.team.hrHours.managed')
    expect(screen.byId('inbox-shift-request-send')).toBeUndefined()
    expect(screen.byId('inbox-hours-editor')).toBeDefined()
    await screen.click('inbox-shift-request-withdraw')
    expect(card(screen)).toContain('inboxBoard.team.hrHours.state.withdrawn')
  })
})

// A typed request is sent on its own, and is still lost with the panel: leaving asks, Save does not send it.
describe.each([
  ['a team', 'team-4', 8],
  ['distribution', 'distribution', 12],
])('a typed request on %s', (_, node, userId) => {
  const other = node === 'team-4' ? 9 : 13
  async function typed() {
    const screen = await mountBoard({ path: `/inbox/rules?node=${node}`, rules: [], capabilities: MANAGE, extra: HR, prepare: (server) => {
      server.agents = [...server.agents, { id: 12, name: 'Huda', available: true, in_shift: true }, { id: 13, name: 'Noor', available: true, in_shift: true }]
      server.hr[userId] = hrSource()
      server.settings.agent_shifts_enabled = true
    } })
    await screen.click(`inbox-team-member-${userId}`)
    await screen.set('inbox-shift-request-note', 'Mornings')
    return screen
  }

  it('is kept while the person is closed or another is opened, and is not part of Save', async () => {
    const screen = await typed()
    expect(disabled(screen, 'inbox-board-panel-save')).toBe(true)
    await screen.click(`inbox-team-member-${userId}`)
    await screen.click(`inbox-team-member-${other}`)
    await screen.click(`inbox-team-member-${userId}`)
    expect(screen.valueOf('inbox-shift-request-note')).toBe('Mornings')
    expect(screen.writes()).toEqual([])
  })

  it('asks before the panel is left, and Cancel drops it', async () => {
    const screen = await typed()
    await screen.click(`inbox-team-member-${userId}`)
    await screen.click('inbox-board-panel-close')
    expect(screen.byId('question')).toBeDefined()
    await screen.answer(false)
    expect(screen.query()).toEqual({ node })
    await screen.click('inbox-board-panel-cancel')
    expect(screen.query()).toEqual({})
    expect(screen.byId('question')).toBeUndefined()
  })

  it('is nothing to lose once sent, even when the person is closed before the answer', async () => {
    const screen = await typed()
    await screen.set('inbox-shift-request-from', '2026-11-08')
    const press = (id: string) => (screen.byId(id)!.props.onClick as () => unknown)()
    press('inbox-shift-request-send')
    press(`inbox-team-member-${userId}`)
    await settle()
    expect(screen.writes()).toHaveLength(1)
    await screen.click('inbox-board-panel-close')
    expect(screen.byId('question')).toBeUndefined()
    expect(screen.query()).toEqual({})
  })

  it('is nothing to lose once sent', async () => {
    const screen = await typed()
    await screen.set('inbox-shift-request-from', '2026-11-08')
    await screen.click('inbox-shift-request-send')
    await screen.click('inbox-board-panel-close')
    expect(screen.byId('question')).toBeUndefined()
    expect(screen.query()).toEqual({})
  })
})

describe('a named member whose list is not there yet, with member hours off', () => {
  it('shows the loading error of the people with a retry', async () => {
    const screen = await mountBoard({ path: '/inbox/rules?member=12', rules: [], capabilities: MANAGE, extra: HR, refuse: path => path === '/agents' })
    expect(screen.byId('page-state-error')).toBeDefined()
  })
})

// The outcome bell names a person; their request is there whatever the company's member-hours switch says.
describe.each([
  ['a team', 8],
  ['distribution', 12],
])('a named member with member hours off, in %s', (_, userId) => {
  it('shows their request with its refusal, and nobody\'s inbox shift', async () => {
    const screen = await mountBoard({ path: `/inbox/rules?member=${userId}`, rules: [], capabilities: MANAGE, extra: HR, prepare: (server) => {
      server.agents = [...server.agents, { id: 12, name: 'Huda', available: true, in_shift: true }]
      server.hr[userId] = hrSource(shiftRequest({ state: 'rejected', rejection_reason: 'no cover', can_withdraw: false }))
    } })
    expect(card(screen)).toContain('inboxBoard.team.hrHours.state.rejected no cover')
    expect(screen.byId('inbox-team-member-9')).toBeUndefined()
    expect(screen.requests.some(([, path]) => path.endsWith('/shifts'))).toBe(false)
  })
})

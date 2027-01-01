import { describe, expect, it } from 'vitest'
import { findNodes } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../composables/useApi'
import { MANAGE, hrSource, mountBoard, shiftRequest, texts, type BoardOptions, type Screen } from '../board/__tests__/boardHarness'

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
})

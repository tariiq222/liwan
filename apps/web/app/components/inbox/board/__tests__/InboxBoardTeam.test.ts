import { describe, expect, it } from 'vitest'
import { findNodes } from '@liwan/ui/test/helpers/hostRenderer'
import { ApiError } from '../../../../composables/useApi'
import { HOURS, MANAGE, hrSource, mountBoard, rule, settle, texts, type BoardOptions, type Screen } from './boardHarness'

const open = (options: BoardOptions = {}) => mountBoard({ rules: [rule(1)], ...options })
const at = (node: string, options: BoardOptions = {}, channel?: number) =>
  open({ path: `/inbox/rules?${channel ? `channel=${channel}&` : ''}node=${node}`, ...options })
const text = (screen: Screen, id: string) => texts(screen.byId(id)!)
const save = async (screen: Screen) => { (screen.byId('inbox-board-panel')!.props.onSubmit as (event: unknown) => void)({ preventDefault: () => {} }); await settle() }
const savable = (screen: Screen) => screen.byId('inbox-board-panel-save')!.props.disabled === false
const ofType = (screen: Screen, type: string) => findNodes(screen.root, node => node.type === type)
const people = (screen: Screen) => ofType(screen, 'SharedPersonAvatar').map(node => (node.props.people as { name: string }[]).map(({ name }) => name))
const labelOf = (screen: Screen, id: string) => screen.board.props.nodes.find((node: { id: string }) => node.id === id).label
const reception = { id: 4, name: 'Reception' }
/** The first channel starts with the team. */
const landing: BoardOptions = { prepare: (server) => { server.channels[0]!.team = reception } }
const withTeam = rule(1, null, { team: reception })
/** Opens the first day of a member's editor, which is an edit of their shift. */
const setDay = async (screen: Screen, userId: number) => {
  const day = findNodes(screen.byId(`inbox-team-member-hours-${userId}`)!, node => node.props['data-testid'] === 'inbox-hours-day-0')[0]!
  const toggle = findNodes(day, node => node.type === 'USwitch')[0]!
  ;(toggle.props['onUpdate:modelValue'] as (value: boolean) => void)(true)
  await settle()
}
/** The ranges a weekly editor holds, which the reader changes in place. */
const firstTime = (screen: Screen, label: string) => findNodes(screen.byId(label)!, node => node.type === 'SharedTimeSelect')[0]!
const setTime = async (screen: Screen, label: string, value: string) => { (firstTime(screen, label).props['onUpdate:modelValue'] as (value: string) => void)(value); await settle() }

const WORKDAY = { weekday: 0, from: '09:00', to: '17:00' }
/** Opens Monday in the weekly hours of a person, which starts at the usual working day. */
const openDay = async (screen: Screen, userId: number) => {
  const day = findNodes(screen.byId(`inbox-team-member-hours-${userId}`)!, node => node.props['data-testid'] === 'inbox-hours-day-0')[0]!
  ;(findNodes(day, node => node.type === 'USwitch')[0]!.props['onUpdate:modelValue'] as (value: boolean) => void)(true)
  await settle()
}
const teamless: BoardOptions['prepare'] = (server) => { server.agents = [...server.agents, { id: 12, name: 'Huda', available: true, in_shift: true }] }

/** The three features that let HR own an agent's working time; Sara's is HR's, Omar's the inbox's. */
const HR = ['hr.enabled', 'hr.shifts']
const hrOwnsSara: BoardOptions['prepare'] = (server) => {
  server.hr[8] = hrSource()
  server.settings.agent_shifts_enabled = true
}
const shiftReads = (screen: Screen, userId: number) => screen.requests.filter(([method, path]) => method === 'GET' && path === `/agents/${userId}/shifts`)
const sourceReads = (screen: Screen, userId: number) => screen.requests.filter(([, path]) => path === `/agents/${userId}/shift-source`)

describe('teams on the board', () => {
  it('with the three features on an HR-owned member\'s hours are the HR card and an inbox-owned one\'s the editor', async () => {
    const screen = await at('team-4', { extra: HR, prepare: hrOwnsSara })
    await screen.click('inbox-team-member-8')
    expect(screen.byId('inbox-agent-hr-shifts')).toBeDefined()
    expect(screen.byId('inbox-hours-editor')).toBeUndefined()
    expect(shiftReads(screen, 8)).toEqual([])
    await screen.click('inbox-team-member-9')
    expect(screen.byId('inbox-agent-hr-shifts')).toBeUndefined()
    expect(screen.byId('inbox-hours-editor')).toBeDefined()
    expect(shiftReads(screen, 9)).toHaveLength(1)

    const without = await at('team-4', { extra: ['hr.enabled'], prepare: hrOwnsSara })
    await without.click('inbox-team-member-8')
    expect(without.byId('inbox-hours-editor')).toBeDefined()
    expect(sourceReads(without, 8)).toEqual([])
  })

  it('an HR-owned member adds nothing to the panel\'s Save', async () => {
    const screen = await at('team-4', { extra: HR, prepare: hrOwnsSara })
    await screen.click('inbox-team-member-8')
    await screen.set('inbox-team-name', 'Front desk')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/teams/4', { name: 'Front desk' }]])
  })

  it('a 409 shifts_managed_by_hr from a shift save shows the managed text and reads the source again', async () => {
    let managed = false
    const screen = await at('team-4', {
      extra: HR,
      prepare: (server) => { server.settings.agent_shifts_enabled = true },
      refuse: (path, { method }) => {
        if (method !== 'PUT' || path !== '/agents/8/shifts') return false
        managed = true
        return new ApiError(409, 'shifts_managed_by_hr', 'HR owns these hours')
      },
    })
    await screen.click('inbox-team-member-8')
    screen.server.hr[8] = hrSource()
    await setDay(screen, 8)
    await save(screen)
    expect(managed).toBe(true)
    expect(sourceReads(screen, 8)).toHaveLength(2)
    expect(text(screen, 'inbox-team-member-hours-8')).toContain('inboxBoard.team.hrHours.managed')
    // The edit HR refused is gone, so nothing asks to be saved again.
    expect(savable(screen)).toBe(false)
  })

  it('an agent in no team gets the same card on the distribution panel', async () => {
    const screen = await at('distribution', { extra: HR, prepare: (server) => { teamless(server); server.hr[12] = hrSource(); server.settings.agent_shifts_enabled = true } })
    await screen.click('inbox-team-member-12')
    expect(screen.byId('inbox-agent-hr-shifts')).toBeDefined()
    expect(screen.byId('inbox-hours-editor')).toBeUndefined()
  })

  it('the member-hours switch shows how many follow HR', async () => {
    const screen = await at('distribution', { extra: HR })
    expect(text(screen, 'inbox-team-member-hours-followers')).toBe('inboxBoard.team.hrHours.followers 1 3inboxBoard.team.hrHours.followersHint')
    const without = await at('distribution')
    expect(without.byId('inbox-team-member-hours-followers')).toBeUndefined()
    expect(without.requests.some(([, path]) => path === '/hr/shift-ownership')).toBe(false)
  })

  it('a member named in the address has their hours open', async () => {
    const screen = await open({ path: '/inbox/rules?node=team-4&member=9', prepare: (server) => { server.settings.agent_shifts_enabled = true } })
    expect(screen.byId('inbox-team-member-hours-9')).toBeDefined()
    expect(screen.byId('inbox-team-member-hours-8')).toBeUndefined()
    await screen.click('inbox-team-member-9')
    expect(screen.byId('inbox-team-member-hours-9')).toBeUndefined()
  })

  it('the end node names the channel\'s team with its members, and the general inbox when it has none or team is off', async () => {
    const screen = await open(landing)
    expect(screen.errors).toEqual([])
    expect(labelOf(screen, 'general')).toBe('Reception')
    expect(text(screen, 'inbox-board-general')).toContain('Reception')
    expect(people(screen)).toEqual([['Sara', 'Omar']])
    for (const other of [await open(), await open({ ...landing, off: ['inbox.team'] })]) {
      expect(labelOf(other, 'general')).toBe('inboxBoard.units.general.title')
      expect(people(other)).toEqual([])
    }
  })

  it('does not say a team is empty to a user the server names no members to', async () => {
    const empty: BoardOptions = { prepare: (server) => { landing.prepare!(server); server.teams[0]!.members = [] } }
    expect(text(await open(empty), 'inbox-board-general')).toContain('inboxBoard.team.noMembers')
    const channels = await open({ ...empty, capabilities: ['inbox.channels.manage'] })
    expect(text(channels, 'inbox-board-general')).toContain('Reception')
    expect(text(channels, 'inbox-board-general')).not.toContain('inboxBoard.team.noMembers')
  })

  it('the rule\'s team card names the team with its members and opens its settings', async () => {
    const screen = await open({ rules: [withTeam, rule(2)] })
    expect(text(screen, 'inbox-board-rule-1-team')).toContain('Reception')
    expect(people(screen)).toEqual([['Sara', 'Omar']])
    await screen.click('inbox-board-rule-1-team')
    expect(screen.query()).toEqual({ node: 'team-4' })
    expect(screen.valueOf('inbox-team-name')).toBe('Reception')
    expect(text(screen, 'inbox-board-rule-2-team')).toContain('inboxBoard.rule.noTeam')
    await screen.click('inbox-board-rule-2-team')
    expect(screen.query()).toEqual({ node: 'rule-2.then' })
  })

  it('opens the rule\'s action for a team this company does not list', async () => {
    const screen = await open({ rules: [rule(1, null, { team: { id: 77, name: 'Branch' } })] })
    await screen.click('inbox-board-rule-1-team')
    expect(screen.query()).toEqual({ node: 'rule-1.then' })
  })

  it('reaches the same settings without a pointer, from the rule\'s action and from the end node', async () => {
    const action = await at('rule-1.then', { rules: [withTeam] })
    await action.click('inbox-rule-team-settings')
    expect(action.query()).toEqual({ node: 'team-4' })
    const list = await at('general')
    await list.click('inbox-board-team-4')
    expect(list.query()).toEqual({ node: 'team-4' })
    expect((await at('rule-1.then')).byId('inbox-rule-team-settings')).toBeUndefined()
  })

  it('the team panel saves name, members and its own policy in one Save', async () => {
    const screen = await at('team-4')
    expect(savable(screen)).toBe(false)
    await screen.set('inbox-team-name', ' Front desk ')
    await screen.set('inbox-team-members', [8])
    await screen.set('inbox-team-policy', 'round_robin')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/teams/4', { name: 'Front desk', member_ids: [8], assignment_policy: 'round_robin' }]])
    expect(screen.toast).toHaveBeenCalledWith({ title: 'inbox.settings.saved', color: 'success' })
    expect([savable(screen), screen.errors]).toEqual([false, []])
  })

  it('sends only what changed, so an account it does not list stays in the team', async () => {
    const screen = await at('team-4')
    await screen.set('inbox-team-policy', 'manual')
    await save(screen)
    await screen.set('inbox-team-policy', 'inherit')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/teams/4', { assignment_policy: 'manual' }], ['PATCH', '/teams/4', { assignment_policy: null }]])
  })

  it('keeps the members closed to a support account that may not change them', async () => {
    const screen = await at('team-4', { support: true })
    expect(screen.byId('inbox-team-members')!.props.disabled).toBe(true)
    expect(ofType(screen, 'UFormField').map(node => node.props.description)).toContain('access.supportAccess.locked')
    await screen.set('inbox-team-name', 'Desk')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/teams/4', { name: 'Desk' }]])
  })

  it('a team needs a name, and shows the server\'s word on it at the field', async () => {
    const screen = await at('team-4', { refuse: (path, { method }) => method === 'PATCH' && path === '/teams/4' && new ApiError(422, 'invalid', 'name taken', 'name') })
    await screen.set('inbox-team-name', '  ')
    expect(savable(screen)).toBe(false)
    await screen.set('inbox-team-name', 'Sales')
    await save(screen)
    expect(ofType(screen, 'UFormField').map(node => node.props.error)).toContain('name taken')
    expect([screen.valueOf('inbox-team-name'), savable(screen)]).toEqual(['Sales', true])
  })

  it('own hours start from the company\'s and save through the team hours route', async () => {
    const screen = await at('team-4')
    expect(screen.byId('inbox-hours-editor')).toBeUndefined()
    await screen.set('inbox-team-hours-own', true)
    expect(screen.byId('inbox-hours-editor')).toBeDefined()
    // Turning it back off is no edit.
    await screen.set('inbox-team-hours-own', false)
    expect(savable(screen)).toBe(false)
    await screen.set('inbox-team-hours-own', true)
    await setTime(screen, 'inbox-hours-day-6', '10:00')
    await save(screen)
    const days = HOURS.days.map(day => (day.weekday === 6 ? { ...day, from: '10:00' } : day)).sort((a, b) => a.weekday - b.weekday)
    expect(screen.writes()).toEqual([['PUT', '/teams/4/working-hours', { working_hours: { ...HOURS, days } }]])
    await screen.set('inbox-team-hours-own', false)
    await save(screen)
    expect(screen.writes().at(-1)).toEqual(['PUT', '/teams/4/working-hours', { working_hours: null }])
  })

  it('own hours appear only with automation on, for who may manage it', async () => {
    for (const options of [{ off: ['inbox.automation'] }, { capabilities: ['inbox.settings.manage'] }] satisfies BoardOptions[]) {
      const screen = await at('team-4', options)
      expect(screen.byId('inbox-team-hours-own')).toBeUndefined()
      expect(screen.requests.some(([, path]) => path.includes('/teams/4/working-hours'))).toBe(false)
      // The members' shifts need the team module alone.
      expect(screen.byId('inbox-team-member-hours')).toBeDefined()
    }
  })

  it('the member-hours switch follows the team\'s own hours, or a switch that is already on', async () => {
    const screen = await at('team-4')
    expect(screen.byId('inbox-team-member-hours')).toBeUndefined()
    await screen.set('inbox-team-hours-own', true)
    expect(screen.byId('inbox-team-member-hours')).toBeDefined()
    expect(ofType(screen, 'SharedSettingRow').map(node => node.props.description)).toContain('inboxBoard.team.memberHoursHint')
    const on = await at('team-4', { prepare: (server) => { server.settings.agent_shifts_enabled = true } })
    expect(on.byId('inbox-team-member-hours')).toBeDefined()
  })

  it('the member-hours switch writes agent_shifts_enabled and each member saves a weekly shift', async () => {
    const screen = await at('team-4', { prepare: (server) => { server.teamHours[4] = HOURS } })
    expect(screen.byId('inbox-team-member-8')).toBeUndefined()
    await screen.set('inbox-team-member-hours', true)
    await screen.click('inbox-team-member-8')
    const day = () => findNodes(screen.byId('inbox-team-member-hours-8')!, node => node.props['data-testid'] === 'inbox-hours-day-0')[0]!
    ;(findNodes(day(), node => node.type === 'USwitch')[0]!.props['onUpdate:modelValue'] as (value: boolean) => void)(true)
    await settle()
    // Opening another member keeps the first one's edit.
    await screen.click('inbox-team-member-9')
    await screen.click('inbox-team-member-8')
    expect(findNodes(day(), node => node.type === 'SharedTimeSelect')).toHaveLength(2)
    await save(screen)
    expect(screen.writes()).toEqual([
      ['PATCH', '/api/v1/settings/inbox', { agent_shifts_enabled: true }],
      ['PUT', '/agents/8/shifts', { ranges: [{ weekday: 0, from: '09:00', to: '17:00' }] }],
    ])
    expect([savable(screen), screen.errors]).toEqual([false, []])
  })

  it('offers the hours of a member added in the draft, and saves none of one taken out again', async () => {
    const screen = await at('team-4', { prepare: (server) => { server.settings.agent_shifts_enabled = true } })
    const pick = async (...ids: number[]) => {
      const picker = screen.byId('inbox-team-members')!
      ;(picker.props['onUpdate:modelValue'] as (ids: number[]) => void)(ids)
      ;(picker.props.onResolve as (people: { id: number; name: string }[]) => void)(ids.map(id => ({ id, name: `person ${id}` })))
      await settle()
    }
    await pick(8, 9, 10)
    expect(text(screen, 'inbox-board-panel')).toContain('person 10')
    await screen.click('inbox-team-member-10')
    await openDay(screen, 10)
    await pick(8, 9)
    expect(screen.byId('inbox-team-member-10')).toBeUndefined()
    expect(savable(screen)).toBe(false)
    await pick(8, 9, 10)
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/teams/4', { member_ids: [8, 9, 10] }], ['PUT', '/agents/10/shifts', { ranges: [WORKDAY] }]])
  })

  it('says that a member who cannot reply has no hours of their own', async () => {
    const screen = await at('team-4', {
      prepare: (server) => { server.settings.agent_shifts_enabled = true },
      refuse: path => path === '/agents/9/shifts' && new ApiError(404, 'not_found', 'no agent'),
    })
    await screen.click('inbox-team-member-9')
    expect(text(screen, 'inbox-team-member-hours-9')).toContain('inboxBoard.team.memberCannotReply')
  })

  it('keeps what a refused part of one Save still holds, and says that the rest was saved', async () => {
    let refused = true
    const screen = await at('team-4', { refuse: (path, { method }) => refused && method === 'PUT' && path === '/teams/4/working-hours' })
    await screen.set('inbox-team-name', 'Desk')
    await screen.set('inbox-team-hours-own', true)
    await save(screen)
    expect(text(screen, 'inbox-team-error')).toContain('inboxBoard.partlySaved')
    expect(savable(screen)).toBe(true)
    refused = false
    await save(screen)
    expect(screen.writes().map(([method, path]) => `${method} ${path}`)).toEqual(['PATCH /teams/4', 'PUT /teams/4/working-hours', 'PUT /teams/4/working-hours'])
    expect([savable(screen), screen.byId('inbox-team-error')]).toEqual([false, undefined])
  })

  it('team-new creates a team and selects it', async () => {
    // The distribution step read the company's settings already.
    const screen = await at('general', { prepare: (server) => { server.settings.agent_shifts_enabled = true } })
    await screen.click('inbox-board-team-add')
    expect(screen.query()).toEqual({ node: 'team-new' })
    // Hours belong to a team that exists.
    expect(['inbox-team-hours-own', 'inbox-team-member-hours', 'inbox-board-team-delete'].map(screen.byId)).toEqual([undefined, undefined, undefined])
    await screen.set('inbox-team-name', 'Sales')
    await screen.set('inbox-team-members', [9])
    await save(screen)
    expect(screen.writes()).toEqual([['POST', '/teams', { name: 'Sales', member_ids: [9], assignment_policy: null }]])
    expect(screen.query()).toEqual({ node: 'team-41' })
    expect(screen.valueOf('inbox-team-name')).toBe('Sales')
    expect(screen.byId('question')).toBeUndefined()
  })

  it('delete asks inline, and the steps that named the team follow', async () => {
    const screen = await at('team-4', { ...landing, rules: [withTeam] })
    await screen.set('inbox-team-name', 'Edited')
    await screen.click('inbox-board-team-delete')
    expect(screen.writes()).toEqual([])
    screen.server.rules = [rule(1)]
    screen.server.channels[0]!.team = null
    await screen.click('inline-confirm-action')
    expect(screen.writes()).toEqual([['DELETE', '/teams/4']])
    expect(screen.query()).toEqual({})
    expect(screen.toast).not.toHaveBeenCalled()
    expect(labelOf(screen, 'general')).toBe('inboxBoard.units.general.title')
    expect(text(screen, 'inbox-board-rule-1-team')).toContain('inboxBoard.rule.noTeam')
  })

  it('a new name of a team reaches the rule and the end node', async () => {
    const screen = await at('team-4', { ...landing, rules: [withTeam] })
    await screen.set('inbox-team-name', 'Desk')
    screen.server.rules = [rule(1, null, { team: { id: 4, name: 'Desk' } })]
    screen.server.channels[0]!.team = { id: 4, name: 'Desk' }
    await save(screen)
    expect(text(screen, 'inbox-board-rule-1-team')).toContain('Desk')
    expect(labelOf(screen, 'general')).toBe('Desk')
  })

  it('leaving an edited team asks first', async () => {
    const screen = await at('team-4')
    await screen.set('inbox-team-name', 'Desk')
    await screen.act('update:selected', 'general')
    expect(screen.byId('question')).toBeDefined()
    await screen.answer(false)
    expect([screen.query(), screen.valueOf('inbox-team-name')]).toEqual([{ node: 'team-4' }, 'Desk'])
  })
})

describe('where a conversation starts', () => {
  it('the start panel changes the channel\'s default team only with inbox.channels.manage', async () => {
    const screen = await at('start')
    expect(screen.valueOf('inbox-start-team')).toBe('none')
    await screen.set('inbox-start-team', '4')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/channels/1', { team_id: 4 }]])
    expect(labelOf(screen, 'general')).toBe('Reception')
    expect([savable(screen), screen.errors]).toEqual([false, []])

    const reader = await at('start', { capabilities: ['inbox.automation.manage'] })
    expect(reader.byId('inbox-board-panel-save')).toBeUndefined()
    expect(reader.byId('inbox-start-team')!.props.disabled).toBe(true)
  })

  it('offers no team field with team off', async () => {
    const screen = await at('start', { off: ['inbox.team'] })
    expect(screen.byId('inbox-board-panel')).toBeDefined()
    expect([screen.byId('inbox-start-team'), screen.byId('inbox-board-panel-save')]).toEqual([undefined, undefined])
  })

  it('lets support name the first team of a channel and change none it has', async () => {
    expect((await at('start', { support: true })).byId('inbox-start-team')!.props.disabled).toBe(false)
    const held = await at('start', { ...landing, support: true })
    expect(held.byId('inbox-start-team')!.props.disabled).toBe(true)
    expect(held.byId('inbox-board-panel-save')).toBeUndefined()
  })

  it('says in the end node\'s panel where the channel\'s conversations land', async () => {
    expect(text(await at('general', landing), 'inbox-board-panel')).toContain('inboxBoard.general.landsTeam WhatsApp Reception')
    const none = await at('general')
    expect(text(none, 'inbox-board-panel')).toContain('inboxBoard.general.landsGeneral WhatsApp')
    await none.click('inbox-board-landing-change')
    expect(none.query()).toEqual({ node: 'start' })
  })
})

describe('distribution', () => {
  it('saves assignment_policy and unavailable_release, and nothing of the other policies', async () => {
    const screen = await at('distribution')
    expect(text(screen, 'inbox-board-distribution')).toContain('inboxBoard.distribution.assignment.manual')
    await screen.set('inbox-assignment', 'least_open')
    await screen.set('inbox-unavailable-release', 'release')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/api/v1/settings/inbox', { assignment_policy: 'least_open', unavailable_release: 'release' }]])
    expect(text(screen, 'inbox-board-distribution')).toContain('inboxBoard.distribution.assignment.least_open')
    expect([savable(screen), screen.errors]).toEqual([false, []])
  })

  it('holds the company\'s member-hours switch and the shifts of agents who are in no team', async () => {
    const screen = await at('distribution', { prepare: teamless })
    expect(ofType(screen, 'SharedSettingRow').map(node => node.props.description)).toEqual(['inboxBoard.team.memberHoursHint'])
    expect(screen.requests.some(([, path]) => path === '/agents')).toBe(false)
    await screen.set('inbox-team-member-hours', true)
    // Sara is in a team, whose settings hold her hours.
    expect([8, 12].map(id => Boolean(screen.byId(`inbox-team-member-${id}`)))).toEqual([false, true])
    await screen.click('inbox-team-member-12')
    await openDay(screen, 12)
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/api/v1/settings/inbox', { agent_shifts_enabled: true }], ['PUT', '/agents/12/shifts', { ranges: [WORKDAY] }]])
    expect([savable(screen), screen.errors]).toEqual([false, []])
  })

  it('keeps a refused shift for another Save and says that the rest was saved', async () => {
    const screen = await at('distribution', { prepare: teamless, refuse: (path, { method }) => method === 'PUT' && path === '/agents/12/shifts' })
    await screen.set('inbox-team-member-hours', true)
    await screen.click('inbox-team-member-12')
    await openDay(screen, 12)
    await save(screen)
    expect(text(screen, 'inbox-distribution-error')).toContain('inboxBoard.partlySaved')
    expect(savable(screen)).toBe(true)
  })

  it('says that every agent is in a team, and shows a failed list with a way to ask again', async () => {
    const on: BoardOptions = { prepare: (server) => { server.settings.agent_shifts_enabled = true } }
    expect(text(await at('distribution', on), 'inbox-board-panel')).toContain('inboxBoard.distribution.noTeamless')
    const failed = await at('distribution', { ...on, refuse: path => path === '/agents' })
    expect(text(failed, 'inbox-board-panel')).not.toContain('inboxBoard.distribution.noTeamless')
    expect(failed.byId('inbox-team-member-hours')!.props.disabled).toBe(false)
    const asked = () => failed.requests.filter(([, path]) => path === '/agents').length
    const before = asked()
    await (failed.byId('page-state-error')!.props.onRetry as () => unknown)()
    await settle()
    expect(asked()).toBeGreaterThan(before)
  })

  it('counts the members of every team, however many pages of teams there are', async () => {
    const screen = await at('distribution', {
      prepare: (server) => {
        teamless!(server)
        server.settings.agent_shifts_enabled = true
        server.teams = [...server.teams, ...Array.from({ length: 200 }, (_, index) => ({ id: 100 + index, name: `team ${index}`, members: index === 199 ? [{ id: 12, name: 'Huda' }] : [], assignment_policy: null }))]
      },
    })
    expect(screen.byId('inbox-team-member-12')).toBeUndefined()
  })

  it('stays open to support: the server fences who sees a conversation, not who it goes to', async () => {
    const screen = await at('distribution', { support: true })
    expect(screen.byId('inbox-assignment')!.props.disabled).toBe(false)
  })

  it('with inbox.team off no team stop or card is drawn', async () => {
    const screen = await open({ ...landing, retained: ['inbox.team'], rules: [withTeam] })
    const nodes = screen.board.props.nodes as { id: string; stops: string[] }[]
    expect(nodes.flatMap(node => node.stops).filter(stop => stop.startsWith('team-'))).toEqual([])
    expect(screen.byId('inbox-board-rule-1-team')).toBeUndefined()
    expect(screen.requests.some(([, path]) => path === '/teams')).toBe(false)
  })

  it('in the shared box offers the assignment choice alone, and saves nothing else', async () => {
    const screen = await at('distribution', { retained: ['inbox.team'], prepare: (server) => { server.settings.agent_shifts_enabled = true } })
    expect(screen.errors).toEqual([])
    expect([screen.byId('inbox-unavailable-release'), screen.byId('inbox-team-member-hours')]).toEqual([undefined, undefined])
    expect(text(screen, 'inbox-board-distribution')).not.toContain('inboxBoard.distribution.releaseLabel')
    await screen.set('inbox-assignment', 'round_robin')
    await save(screen)
    expect(screen.writes()).toEqual([['PATCH', '/api/v1/settings/inbox', { assignment_policy: 'round_robin' }]])
    expect(text(screen, 'inbox-board-distribution')).toContain('inboxBoard.distribution.assignment.round_robin')
    for (const path of ['/teams', '/agents']) expect(screen.requests.some(request => request[1] === path), path).toBe(false)
  })
})

describe('who may change them', () => {
  const PANELS = ['start', 'general', 'team-4', 'distribution']
  it.each([['a demo tenant', { demo: true }], ['a tenant that can only read', { writable: false }]] as const)('%s sees every panel and changes nothing', async (_name, options) => {
    for (const node of PANELS) {
      const screen = await at(node, { ...options, prepare: (server) => { server.teamHours[4] = HOURS; server.settings.agent_shifts_enabled = true } })
      expect(screen.errors, node).toEqual([])
      expect(screen.byId('inbox-board-panel'), node).toBeDefined()
      for (const control of ['inbox-board-panel-save', 'inbox-board-team-add', 'inbox-board-team-delete']) expect(screen.byId(control), `${node} ${control}`).toBeUndefined()
      for (const field of ['inbox-start-team', 'inbox-team-name', 'inbox-team-members', 'inbox-team-policy', 'inbox-team-hours-own', 'inbox-team-member-hours', 'inbox-assignment', 'inbox-unavailable-release']) {
        const control = screen.byId(field)
        if (control) expect(control.props.disabled, `${node} ${field}`).toBe(true)
      }
    }
    expect((await at('team-new', options)).query()).toEqual({})
  })

  it('a rule manager reads a team and changes nothing of it', async () => {
    const screen = await at('team-4', { capabilities: MANAGE.filter(capability => capability !== 'inbox.settings.manage') })
    expect(screen.byId('inbox-team-name')!.props.disabled).toBe(true)
    expect(screen.byId('inbox-board-panel-save')).toBeUndefined()
    // The company settings and the shifts are not theirs to read.
    expect(screen.byId('inbox-team-member-hours')).toBeUndefined()
    expect(screen.requests.some(([, path]) => path === '/api/v1/settings/inbox')).toBe(false)
  })
})

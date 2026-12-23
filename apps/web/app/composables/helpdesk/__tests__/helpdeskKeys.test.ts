import { describe, expect, it } from 'vitest'
import { HELPDESK_LIST_KEYS, helpdeskApiQuery, initialTicketTeam, parseHelpdeskListQuery } from '../helpdeskKeys'

describe('initialTicketTeam', () => {
  const teams = [{ id: 3 }, { id: 7 }]

  it("starts on the tenant's default team, not on the first team of the list", () => {
    expect(initialTicketTeam({ default_team_id: 7, teams })).toBe(7)
  })

  it('falls back to the first team when the settings name none, and to nothing without a team', () => {
    expect(initialTicketTeam({ default_team_id: null, teams })).toBe(3)
    expect(initialTicketTeam({ default_team_id: null, teams: [] })).toBeUndefined()
  })
})

describe('the request type filter of the list', () => {
  it('reads a known request type from the URL and ignores any other value', () => {
    expect(parseHelpdeskListQuery({ requestType: 'app_trial' }).requestType).toBe('app_trial')
    expect(parseHelpdeskListQuery({ requestType: 'complaint' }).requestType).toBeNull()
    expect(parseHelpdeskListQuery({}).requestType).toBeNull()
  })

  it('is kept in the list location and sent to the API as request_type only when set', () => {
    expect(HELPDESK_LIST_KEYS).toContain('requestType')
    expect(helpdeskApiQuery(parseHelpdeskListQuery({ requestType: 'issue' }))).toMatchObject({ request_type: 'issue' })
    expect(helpdeskApiQuery(parseHelpdeskListQuery({}))).not.toHaveProperty('request_type')
  })
})

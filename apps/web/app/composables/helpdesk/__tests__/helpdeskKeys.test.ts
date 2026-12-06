import { describe, expect, it } from 'vitest'
import { initialTicketTeam } from '../helpdeskKeys'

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

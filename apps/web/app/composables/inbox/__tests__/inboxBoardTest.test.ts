import { describe, expect, it } from 'vitest'
import type { InboxRule, InboxRuleTestResult } from '@liwan/contracts'
import { testHighlights } from '../inboxBoardTest'

const rule = (id: number, extra: Partial<InboxRule> = {}): InboxRule => ({
  id, company_id: 1, sequence: id * 10, channel: null, flow: null, name: `rule ${id}`, active: true, match_kind: 'any', keywords: [], option_id: null,
  flow_field_key: null, flow_answer_value: null, hours: 'any', stop: true, reply: null, resolve: true, team: null, assignee: null, tags: [],
  priority: null, ...extra,
})
const RULES = [rule(1), rule(2, { team: { id: 4, name: 'Sales' } }), rule(3)]
const tried = (extra: Partial<InboxRuleTestResult> = {}, teams = true) => testHighlights({ inside_hours: true, auto_message: null, rules: [], ...extra }, RULES, teams)
const matched = (...ids: number[]) => ids.map(id => ({ id, name: `rule ${id}` }))

describe('the steps a tried message passes', () => {
  it('lights welcome inside hours and away outside', () => {
    expect(tried({ auto_message: 'welcome' })).toEqual(['start', 'hours', 'welcome', 'distribution', 'general'])
    expect(tried({ inside_hours: false, auto_message: 'away' })).toEqual(['start', 'hours', 'away', 'distribution', 'general'])
    expect(tried()).toEqual(['start', 'hours', 'distribution', 'general'])
  })

  it('lights matched rules only', () => {
    expect(tried({ rules: matched(1, 3) })).toEqual(['start', 'hours', 'rule-1', 'rule-3', 'distribution', 'general'])
  })

  it('ends at general unless a matched rule moved the conversation', () => {
    expect(tried({ rules: matched(1, 2) })).toEqual(['start', 'hours', 'rule-1', 'rule-2'])
    // With teams off a rule moves nothing, whatever team it still names.
    expect(tried({ rules: matched(1, 2) }, false)).toEqual(['start', 'hours', 'rule-1', 'rule-2', 'distribution', 'general'])
  })
})

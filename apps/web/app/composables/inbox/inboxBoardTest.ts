import type { InboxRule, InboxRuleTestResult } from '@liwan/contracts'
import { ruleUnitId } from './inboxBoardNodes'

/**
 * The steps a tried message passes, by the ids and stops of the board. A rule that moves the conversation to a team ends
 * the journey there; with `teams` off no rule moves one.
 */
export function testHighlights(result: InboxRuleTestResult, rules: readonly InboxRule[], teams: boolean): string[] {
  const matched = new Set(result.rules.map(({ id }) => id))
  const moved = teams && rules.some(rule => matched.has(rule.id) && rule.team)
  return [
    'start', 'hours',
    ...(result.auto_message ? [result.auto_message] : []),
    ...[...matched].map(ruleUnitId),
    ...(moved ? [] : ['distribution', 'general']),
  ]
}

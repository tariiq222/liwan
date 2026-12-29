import type { InboxRule, InboxRuleTestResult } from '@liwan/contracts'
import { ruleUnitId } from './inboxBoardNodes'

/** The steps a tried message passes, by the ids and stops of the board. A rule that moves the conversation to a team ends the journey there. */
export function testHighlights(result: InboxRuleTestResult, rules: readonly InboxRule[]): string[] {
  const matched = new Set(result.rules.map(({ id }) => id))
  const moved = rules.some(rule => matched.has(rule.id) && rule.department)
  return [
    'start', 'hours',
    ...(result.auto_message ? [result.auto_message] : []),
    ...[...matched].map(ruleUnitId),
    ...(moved ? [] : ['distribution', 'general']),
  ]
}

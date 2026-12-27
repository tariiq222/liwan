import type { HrLeaveApproval, HrLeaveState } from '@liwan/contracts'

export type HrLeaveDecisionFeedbackKey =
  | 'hr.leave.decided.final'
  | 'hr.leave.decided.waitsForHr'
  | 'hr.leave.decided.waitsForNextStage'
  | 'hr.leave.decided.refused'

type DecisionState = HrLeaveState | HrLeaveApproval['state']

/** Maps the state returned by a leave or workflow-approval decision to its toast locale key. */
export function hrLeaveDecisionFeedback(state: DecisionState): HrLeaveDecisionFeedbackKey | null {
  switch (state) {
    case 'validate':
    case 'done':
      return 'hr.leave.decided.final'
    case 'validate1':
      return 'hr.leave.decided.waitsForHr'
    case 'pending':
      return 'hr.leave.decided.waitsForNextStage'
    case 'refuse':
    case 'rejected':
      return 'hr.leave.decided.refused'
    case 'confirm':
    case 'cancel':
    case 'draft':
    case 'returned':
    case 'withdrawn':
      return null
    default: {
      const unexpected: never = state
      throw new Error(`Unexpected leave decision state: ${String(unexpected)}`)
    }
  }
}

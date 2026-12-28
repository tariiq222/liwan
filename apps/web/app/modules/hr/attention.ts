import type { AppAttentionProvider } from '../types'

/** Leave requests in the page's own pending queue that I can approve. Leave only: payroll and compensation data never appear here. */
export const leaveApprovalAttention: AppAttentionProvider = {
  id: 'hr-leave-approvals',
  module: 'hr',
  work: 'decide',
  // A direct manager decides by relationship while holding only read; the server's `can_approve` picks the rows.
  capability: 'hr.leave.read',
  queryKey: ['hr', 'leave', 'attention', 'approvals'],
  load: async (...args) => (await import('./attentionLoaders')).loadHrLeaveApprovals(...args),
}

/** Pending cancellation decisions use their own queue, including stale requests a manager can refuse. */
export const leaveCancellationAttention: AppAttentionProvider = {
  id: 'hr-leave-cancellations',
  module: 'hr',
  work: 'decide',
  capability: 'hr.leave.approve',
  queryKey: ['hr', 'leave', 'attention', 'cancellations'],
  load: async (...args) => (await import('./attentionLoaders')).loadHrLeaveCancellations(...args),
}

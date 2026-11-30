/** Enqueue refusals that no retry can change, shared by the enqueue step and the recovery pass. A workspace slug that
 *  is taken or belongs to another customer stays taken, so neither side spends retries on it. This module imports
 *  nothing: fulfillment and its recovery import each other, and a constant read across that cycle is not initialised yet. */
export const UNRETRYABLE_ENQUEUE_REFUSALS = ['renewal_missing', 'enrollment_base_catalog_missing', 'enrollment_link_conflict',
  'idempotency_conflict', 'shared_replay_forbidden', 'workspace_slug_unavailable']

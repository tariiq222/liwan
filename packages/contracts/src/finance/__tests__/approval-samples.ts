export const NO_APPROVAL = {
  required: false, status: 'not_required' as const, frozen: false, request_id: null, revision: null,
  document_revision: 0, allowed_actions: [], blocked_actions: [],
}

export const NO_APPROVAL_DETAIL = {
  ...NO_APPROVAL, steps: null, events: null, cycle: null, process_revision: null,
}

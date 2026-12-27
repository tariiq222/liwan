import { REQUEST_TYPE_CODES, type RequestTypeCode } from '@liwan/contracts'

// Query keys of the Support Desk. Every key starts with `['helpdesk']`.
export const helpdeskKeys = {
  all: ['helpdesk'] as const,
  list: (params: object) => ['helpdesk', 'list', params] as const,
  detail: (id: number) => ['helpdesk', 'ticket', id] as const,
  messages: (id: number) => ['helpdesk', 'ticket', id, 'messages'] as const,
  reference: (companyId: number | undefined, ticketId?: number | null) => ['helpdesk', 'reference', { companyId, ticketId }] as const,
  summary: (companyId: number | undefined) => ['helpdesk', 'summary', { companyId }] as const,
  settings: (companyId: number | undefined) => ['helpdesk', 'settings', { companyId }] as const,
  resources: (companyId: number | undefined) => ['helpdesk', 'settings', 'resources', { companyId }] as const,
  sla: (companyId: number | undefined) => ['helpdesk', 'settings', 'sla', { companyId }] as const,
  intakes: (companyId: number | undefined) => ['helpdesk', 'settings', 'intakes', { companyId }] as const,
  requestTypes: (companyId: number | undefined) => ['helpdesk', 'settings', 'request-types', { companyId }] as const,
}

/** The team a new ticket's form starts on: the tenant's default team, or the first team when the settings name none. */
export function initialTicketTeam(reference: { default_team_id: number | null; teams: readonly { id: number }[] }): number | undefined {
  return reference.default_team_id ?? reference.teams[0]?.id
}

export type HelpdeskState = 'open' | 'closed' | 'all'
export type HelpdeskAssignee = 'me' | 'none' | null

export interface HelpdeskListState {
  state: HelpdeskState
  q: string
  team: number | null
  stage: number | null
  assignee: HelpdeskAssignee
  priority: string | null
  requestType: RequestTypeCode | null
  sla: 'overdue' | null
  page: number
}

export const HELPDESK_PAGE_SIZE = 25
export const HELPDESK_LIST_KEYS = ['state', 'q', 'team', 'stage', 'assignee', 'priority', 'requestType', 'sla', 'page'] as const
export const HELPDESK_LIST_PATH = '/helpdesk'

const STATES: HelpdeskState[] = ['open', 'closed', 'all']
const ASSIGNEES: HelpdeskAssignee[] = ['me', 'none', null]

function text(value: unknown): string {
  return typeof value === 'string' ? value : ''
}

function positive(value: unknown): number | null {
  const number = Number(text(value))
  return Number.isInteger(number) && number > 0 ? number : null
}

/** The list state of a URL query: unknown values fall back to the default, so a hand-typed link never breaks a page. */
export function parseHelpdeskListQuery(query: Record<string, unknown>): HelpdeskListState {
  const state = text(query.state) as HelpdeskState
  const assignee = query.assignee === undefined ? null : text(query.assignee) as HelpdeskAssignee
  return {
    state: STATES.includes(state) ? state : 'open',
    q: text(query.q).trim(),
    team: positive(query.team),
    stage: positive(query.stage),
    assignee: ASSIGNEES.includes(assignee) ? assignee : null,
    priority: ['low', 'medium', 'high', 'urgent'].includes(text(query.priority)) ? text(query.priority) : null,
    requestType: REQUEST_TYPE_CODES.find(code => code === text(query.requestType)) ?? null,
    sla: text(query.sla) === 'overdue' ? 'overdue' : null,
    page: Math.max(1, positive(query.page) ?? 1),
  }
}

/** The query the API reads: only the filters that are set, plus the page. */
export function helpdeskApiQuery(state: HelpdeskListState): Record<string, string | number> {
  const query: Record<string, string | number> = {
    state: state.state,
    limit: HELPDESK_PAGE_SIZE,
    offset: (state.page - 1) * HELPDESK_PAGE_SIZE,
  }
  if (state.q) query.q = state.q
  if (state.team) query.team = state.team
  if (state.stage) query.stage = state.stage
  if (state.assignee) query.assignee = state.assignee
  if (state.priority) query.priority = state.priority
  if (state.requestType) query.request_type = state.requestType
  if (state.sla) query.sla = state.sla
  return query
}

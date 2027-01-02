import type { ZodType } from 'zod'
import { platformDeletionWithdrawInputSchema, platformDemoActionSchema, platformDemoDropInputSchema, platformDemoExtendInputSchema, type PlatformCapability } from '@liwan/commercial-contracts/platform'
import {
  platformAttentionInputSchema, platformAttentionSchema, platformAuditListInputSchema, platformAuditListSchema, platformBackupStatusSchema, platformCallListInputSchema, platformCallListSchema,
  platformCatalogListSchema, platformDemoListSchema, platformHealthInputSchema, platformHealthSchema, platformHostReleaseListSchema,
  platformOperationDetailInputSchema, platformOperationDetailSchema, platformOperationListInputSchema, platformOperationListSchema,
  platformPageInputSchema, platformSubscriptionStateInputSchema, platformSubscriptionStateSchema,
  platformWorkspaceBackupsInputSchema, platformWorkspaceBackupsSchema, platformWorkspaceListInputSchema,
  platformWorkspaceListSchema, platformWorkspaceStateInputSchema, platformWorkspaceStateSchema,
} from '@liwan/commercial-contracts/platform/read'
import { platformDeletionWithdrawResultSchema } from '../../../shared/platformCenter'

/** How a browser query value becomes a field of the route's input: the control plane's input schemas are strict and typed, a query string is not. */
export type QueryField = { to: string; type: 'int' | 'string' }

/**
 * One route of the browser-facing API. The browser path is the control plane's path without `/v1/platform`, under
 * `/api/platform-center`, so a record page asks for exactly the record the control plane names.
 * A read is a GET whose query becomes the route's `input`; a write is a POST whose JSON body is the input.
 */
export type PlatformCenterRoute = {
  /** The control plane's route name, which its audit row records. */
  name: string
  method: 'GET' | 'POST'
  /** Matches the path below `/api/platform-center`. */
  pattern: RegExp
  /** The control-plane path (below its host) for a match. */
  upstream(match: RegExpExecArray): string
  /** The capability the acting user needs; the control plane checks it again. */
  capability: PlatformCapability
  input: ZodType
  /** Browser query key to input field; a key not listed is refused. GET routes only. */
  query: Readonly<Record<string, QueryField>>
  /** What the control plane answers; the answer is parsed with it again before it reaches the browser. */
  response: ZodType
}

const UUID = '([0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})'
const page: Record<string, QueryField> = { page: { to: 'page', type: 'int' } }
const str = (to: string): QueryField => ({ to, type: 'string' })
const read = (name: string, path: string, capability: PlatformCapability, input: ZodType, response: ZodType, query: Record<string, QueryField> = page): PlatformCenterRoute => ({
  name, method: 'GET', pattern: new RegExp(`^${path}$`), upstream: match => `/v1/platform${match[0]}`, capability, input, query, response,
})

/** The reads, the deletion withdrawal and the two demo actions. There is no route that asks for or confirms a deletion, drives its run, restores a workspace, suspends one or touches an operation. */
export const PLATFORM_CENTER_ROUTES: readonly PlatformCenterRoute[] = [
  read('workspaces.list', '/workspaces', 'workspaces.read', platformWorkspaceListInputSchema, platformWorkspaceListSchema, { ...page, q: str('q'), mode: str('mode') }),
  read('workspaces.state', `/workspaces/${UUID}/state`, 'workspaces.read', platformWorkspaceStateInputSchema, platformWorkspaceStateSchema, {}),
  read('subscriptions.state', '/subscriptions/([1-9][0-9]{0,14})/state', 'workspaces.read', platformSubscriptionStateInputSchema, platformSubscriptionStateSchema, {}),
  read('demos.list', '/demos', 'workspaces.read', platformPageInputSchema, platformDemoListSchema),
  read('operations.list', '/operations', 'workspaces.read', platformOperationListInputSchema, platformOperationListSchema, { ...page, workspace_id: str('workspace_id'), status: str('status') }),
  read('operations.get', `/operations/${UUID}`, 'workspaces.read', platformOperationDetailInputSchema, platformOperationDetailSchema, { source: str('source') }),
  read('backups.list', '/backups', 'backups.read', platformPageInputSchema, platformBackupStatusSchema),
  read('backups.workspace', `/workspaces/${UUID}/backups`, 'backups.read', platformWorkspaceBackupsInputSchema, platformWorkspaceBackupsSchema),
  read('health.components', '/health', 'health.read', platformHealthInputSchema, platformHealthSchema, {}),
  read('attention.list', '/attention', 'workspaces.read', platformAttentionInputSchema, platformAttentionSchema, {}),
  read('releases.catalog', '/releases/catalog', 'releases.read', platformPageInputSchema, platformCatalogListSchema),
  read('releases.hosts', '/releases/hosts', 'releases.read', platformPageInputSchema, platformHostReleaseListSchema),
  read('audit.list', '/audit', 'audit.read', platformAuditListInputSchema, platformAuditListSchema, {
    ...page, action: str('action'), actor: str('actor'), customer_id: str('customer_id'), from: str('from'), to: str('to'),
  }),
  // The control plane filters its call log by the acting user's id under `actor_user_id`; the browser may never send that name (it is the signed actor's), so the filter is `user_id` here.
  read('audit.platform_calls', '/audit/platform-calls', 'audit.read', platformCallListInputSchema, platformCallListSchema, {
    ...page, user_id: { to: 'actor_user_id', type: 'int' }, capability: str('capability'), result: str('result'), route: str('route'),
  }),
  // The id in this path is the owning customer's, not the workspace's: the control plane looks it up in its customers.
  {
    name: 'workspaces.deletion.withdraw', method: 'POST', pattern: new RegExp(`^/workspaces/${UUID}/deletion/withdraw$`),
    upstream: match => `/v1/platform${match[0]}`, capability: 'workspaces.deletion.withdraw', input: platformDeletionWithdrawInputSchema, query: {},
    response: platformDeletionWithdrawResultSchema,
  },
  ...([['extend', platformDemoExtendInputSchema], ['drop', platformDemoDropInputSchema]] as const).map(([action, input]): PlatformCenterRoute => ({
    name: `demos.${action}`, method: 'POST', pattern: new RegExp(`^/demos/(demo-[a-f0-9]{12})/${action}$`),
    upstream: match => `/v1/platform${match[0]}`, capability: 'operations.manage', input, query: {}, response: platformDemoActionSchema,
  })),
]

export function findPlatformCenterRoute(method: string, path: string): { route: PlatformCenterRoute; match: RegExpExecArray } | null {
  for (const route of PLATFORM_CENTER_ROUTES) {
    const match = route.method === method ? route.pattern.exec(path) : null
    if (match) return { route, match }
  }
  return null
}

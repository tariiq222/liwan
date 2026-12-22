import type { Pool } from 'pg'
import { operationStatusesOf } from '@liwan/commercial-contracts'
import {
  platformOperationDetailInputSchema, platformOperationDetailSchema, platformOperationListInputSchema, platformOperationListSchema,
  type PlatformOperationDetailInput, type PlatformOperationListInput,
} from '@liwan/commercial-contracts/platform/read'
import { CommercialHttpError } from '../../commercial/lifecycle.js'
import { allOperations, sharedOperationDetail, withTenantLabels } from '../../operation-feed.js'
import type { PlatformRoute } from '../routes.js'
import { instantOf, instantOrNull, listAnswer, recordAnswer, uuidPath } from './common.js'

// Rows come from the console's own feed and detail readers; each field is named here, so nothing else they carry (`result`, `error`, hosts) can pass.
type FeedRow = {
  id: string; tenant_id: string; tenant_name: string | null; customer_id: string | null; type: string; status: string; stage: string; request_id: string; reason: string
  source: 'legacy' | 'shared'; created_at: Date; updated_at: Date | null; last_event_at: Date | null
}

/** One operation of the list, from a feed row. Also used by the workspace state for its recent operations. */
export function operationItem(row: FeedRow) {
  return {
    id: row.id, workspace_id: row.tenant_id, workspace_name: row.tenant_name, customer_id: row.customer_id, type: row.type, status: row.status, stage: row.stage,
    request_id: row.request_id, reason: row.reason, source: row.source, created_at: instantOf(row.created_at), updated_at: instantOrNull(row.updated_at), last_event_at: instantOrNull(row.last_event_at),
  }
}

/** The console's retry rule: only a failed legacy read operation is retried. */
const RETRYABLE_TYPES = ['tenant.inspect', 'health']
function retryOf(source: FeedRow['source'], status: string, type: string) {
  if (source === 'shared') return { allowed: false, reason: 'shared_not_retryable' }
  const allowed = status === 'failed' && RETRYABLE_TYPES.includes(type)
  return { allowed, reason: allowed ? null : 'only_failed_read_operation' }
}

type DetailRow = FeedRow & {
  events: { stage: string; status: string; at: Date }[]
  abandonment: { state: string; requested_at: string } | null
  recovery: { state: string; requested_at: string } | null
  restore_publication?: { status: string; code: string | null }
  result: Record<string, unknown> | null
}

function detailOf(row: DetailRow) {
  const requestOf = (value: DetailRow['abandonment']) => (value ? { state: value.state, requested_at: value.requested_at } : null)
  return {
    ...operationItem(row),
    events: row.events.map(event => ({ stage: event.stage, status: event.status, at: instantOf(event.at) })),
    abandonment: requestOf(row.abandonment),
    recovery: requestOf(row.recovery),
    publication: row.restore_publication ? { status: row.restore_publication.status, code: row.restore_publication.code } : null,
    deployment_incomplete: row.stage === 'deployment_incomplete' || row.result?.deployment_ready === false,
    backup_unverified: row.type === 'backup' && row.result?.consistency === 'UNVERIFIED',
    retry: retryOf(row.source, row.status, row.type),
  }
}

async function legacyDetail(pool: Pool, id: string): Promise<DetailRow | null> {
  const found = await pool.query('SELECT id,tenant_id,type,status,stage,request_id,reason,result,created_at,updated_at FROM operations WHERE id=$1', [id])
  if (!found.rowCount) return null
  const events = await pool.query('SELECT stage,status,at FROM operation_events WHERE operation_id=$1 ORDER BY id', [id])
  const [labelled] = await withTenantLabels(pool, [found.rows[0]])
  return { ...labelled!, source: 'legacy', last_event_at: null, events: events.rows, abandonment: null, recovery: null }
}

const operationsList: PlatformRoute<PlatformOperationListInput> = {
  name: 'operations.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/operations$/,
  capability: 'workspaces.read',
  input: platformOperationListInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    const feed = await allOperations(pool, input.workspace_id ?? '', input.page, input.status ? operationStatusesOf(input.status) : null)
    return listAnswer(platformOperationListSchema, input.page, feed.items.map(operationItem), feed.total)
  },
}

const operationsGet: PlatformRoute<PlatformOperationDetailInput> = {
  name: 'operations.get',
  method: 'POST',
  pattern: new RegExp(`^/v1/platform/operations/${uuidPath}$`),
  capability: 'workspaces.read',
  input: platformOperationDetailInputSchema,
  target: match => match[1]!,
  async handler({ pool, match, input }) {
    const row: DetailRow | null = input.source === 'shared' ? await sharedOperationDetail(pool, match[1]!) : await legacyDetail(pool, match[1]!)
    if (!row) throw new CommercialHttpError('not_found', 404)
    return recordAnswer(platformOperationDetailSchema, detailOf(row))
  },
}

export const OPERATIONS_ROUTES: readonly PlatformRoute[] = [operationsList, operationsGet]

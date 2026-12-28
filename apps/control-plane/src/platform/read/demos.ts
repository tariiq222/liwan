import { PLATFORM_READ_PAGE_SIZE, platformDemoListSchema, platformPageInputSchema, type PlatformPageInput } from '@liwan/commercial-contracts/platform/read'
import { demoConfig } from '../../config.js'
import type { PlatformRoute } from '../routes.js'
import { instantOf, pageOffset } from './common.js'

type DemoRow = { slug: string; state: string; created_at: Date; expires_at: Date; extended_count: number; lead_id: number | null }

function demoItem(row: DemoRow) {
  return {
    slug: row.slug, state: row.state, created_at: instantOf(row.created_at), expires_at: instantOf(row.expires_at),
    extended_count: row.extended_count, lead_id: row.lead_id,
  }
}

const demosList: PlatformRoute<PlatformPageInput> = {
  name: 'demos.list',
  method: 'POST',
  pattern: /^\/v1\/platform\/demos$/,
  capability: 'workspaces.read',
  input: platformPageInputSchema,
  target: () => null,
  async handler({ pool, input }) {
    // One snapshot covers the page and the total. Only the lead id is taken from the request: its other columns are the visitor's.
    const result = await pool.query(`WITH found AS (
        SELECT s.slug,s.state,s.created_at,s.expires_at,s.extended_count,r.lead_id,s.dropped_at FROM demo_sessions s JOIN demo_requests r ON r.id=s.request_id
      ), page AS (SELECT * FROM found ORDER BY created_at DESC,slug DESC LIMIT ${PLATFORM_READ_PAGE_SIZE} OFFSET $1)
      SELECT totals.total,totals.used,page.* FROM (SELECT count(*)::int AS total, count(*) FILTER (WHERE dropped_at IS NULL)::int AS used FROM found) totals LEFT JOIN page ON true ORDER BY page.created_at DESC,page.slug DESC`,
      [pageOffset(input.page)])
    const rows: DemoRow[] = result.rows.filter(row => row.slug !== null)
    return { status: 200, data: platformDemoListSchema.parse({
      items: rows.map(demoItem), total: result.rows[0].total, page: input.page, page_size: PLATFORM_READ_PAGE_SIZE,
      capacity: { used: result.rows[0].used, limit: demoConfig(process.env)?.maxConcurrent ?? null },
    }) }
  },
}

export const DEMOS_ROUTES: readonly PlatformRoute[] = [demosList]

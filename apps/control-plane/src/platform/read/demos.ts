import { PLATFORM_READ_PAGE_SIZE, platformDemoListSchema, platformPageInputSchema, type PlatformPageInput } from '@liwan/commercial-contracts/platform/read'
import type { PlatformRoute } from '../routes.js'
import { instantOf, listAnswer, pageOffset } from './common.js'

type DemoRow = { slug: string; state: string; created_at: Date; expires_at: Date; extended_count: number; lead_id: number | null }

/** A demo belongs to no tenant, so it never has a workspace. */
function demoItem(row: DemoRow) {
  return {
    slug: row.slug, workspace_id: null, state: row.state, created_at: instantOf(row.created_at), expires_at: instantOf(row.expires_at),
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
        SELECT s.slug,s.state,s.created_at,s.expires_at,s.extended_count,r.lead_id FROM demo_sessions s JOIN demo_requests r ON r.id=s.request_id
      ), page AS (SELECT * FROM found ORDER BY created_at DESC,slug DESC LIMIT ${PLATFORM_READ_PAGE_SIZE} OFFSET $1)
      SELECT totals.total,page.* FROM (SELECT count(*)::int AS total FROM found) totals LEFT JOIN page ON true ORDER BY page.created_at DESC,page.slug DESC`,
      [pageOffset(input.page)])
    const rows: DemoRow[] = result.rows.filter(row => row.slug !== null)
    return listAnswer(platformDemoListSchema, input.page, rows.map(demoItem), result.rows[0].total)
  },
}

export const DEMOS_ROUTES: readonly PlatformRoute[] = [demosList]

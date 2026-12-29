import type { Pool } from 'pg'
import { PLATFORM_READ_PAGE_SIZE, platformDemoListSchema, type PlatformDemoList } from '@liwan/commercial-contracts/platform/read'
import { demoConfig } from '../config.js'
import type { VendorDemo } from '@liwan/commercial-contracts'
import { CommercialHttpError } from '../commercial/lifecycle.js'

type DemoList = Omit<PlatformDemoList, 'items'> & { items: (PlatformDemoList['items'][number] & Pick<VendorDemo, 'cleanup'>)[] }

/** One snapshot for items, total and occupied slots. No visitor fields or entry handles are selected. */
export async function listDemoSessions(pool: Pool, page: number): Promise<DemoList> {
  const result = await pool.query(`WITH found AS (
      SELECT s.slug,s.state,s.created_at,s.expires_at,s.extended_count,r.lead_id,s.dropped_at,
        CASE WHEN s.dropped_at IS NOT NULL THEN 'complete' WHEN s.state IN ('dropping','failed') THEN
          CASE WHEN s.failures > 0 OR s.last_error IS NOT NULL THEN 'retrying' ELSE 'pending' END ELSE 'not_requested' END AS cleanup
      FROM demo_sessions s JOIN demo_requests r ON r.id=s.request_id
    ), page AS (SELECT * FROM found ORDER BY created_at DESC,slug DESC LIMIT ${PLATFORM_READ_PAGE_SIZE} OFFSET $1)
    SELECT totals.total,totals.used,page.* FROM (SELECT count(*)::int AS total, count(*) FILTER (WHERE dropped_at IS NULL)::int AS used FROM found) totals LEFT JOIN page ON true ORDER BY page.created_at DESC,page.slug DESC`,
    [(page - 1) * PLATFORM_READ_PAGE_SIZE])
  const rows = result.rows.filter(row => row.slug !== null)
  const parsed = platformDemoListSchema.safeParse({
    items: rows.map(row => ({ slug: row.slug, state: row.state, created_at: row.created_at.toISOString(), expires_at: row.expires_at.toISOString(), extended_count: row.extended_count, lead_id: row.lead_id })),
    total: result.rows[0].total, page, page_size: PLATFORM_READ_PAGE_SIZE,
    capacity: { used: result.rows[0].used, limit: demoConfig(process.env)?.maxConcurrent ?? null },
  })
  if (!parsed.success) throw new CommercialHttpError('demo_unavailable', 503)
  const list = parsed.data
  return { ...list, items: list.items.map((item, index) => ({ ...item, cleanup: rows[index]!.cleanup })) }
}

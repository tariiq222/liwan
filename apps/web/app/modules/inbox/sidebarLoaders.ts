import { InboxAudienceListSchema, InboxCampaignListSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

export async function loadOutreachCounts(api: AppSearchApi) {
  const [campaigns, audiences] = await Promise.all([
    api('/api/v1/inbox/campaigns', { query: { limit: 1 }, schema: InboxCampaignListSchema }),
    api('/api/v1/inbox/audiences', { query: { limit: 1 }, schema: InboxAudienceListSchema }),
  ])
  return { 'inbox-campaigns': campaigns.total, 'inbox-audiences': audiences.total }
}

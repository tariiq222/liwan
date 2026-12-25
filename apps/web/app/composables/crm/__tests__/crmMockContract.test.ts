import { describe, expect, it } from 'vitest'
import {
  CrmDashboardAgentRowSchema, CrmDashboardSchema, CrmDashboardSourceSchema, CrmOpportunityListSchema, CrmOpportunitySchema,
} from '@liwan/contracts'
import { crmPreviewData } from '../../../../e2e/crm-ui-preview-data.mjs'
import { agentsBlock, opportunities as dashboardOpportunities, sourcesBlock } from '../../../../stories/crm/dashboard/crmDashboardFixtures'
import { opportunities } from '../../../../stories/crm/opportunity/crmOpportunityFixtures'

// The CRM mock and story fixtures answer in the contract's strict shape, so they cannot drift from the server.
const preview = (path: string) => crmPreviewData(path, new URL(`http://mock.example.test${path}?status=all`))

describe('crm preview mock', () => {
  it('answers the list, each record and the dashboard in the contract shape', () => {
    const list = CrmOpportunityListSchema.parse(preview('/api/v1/crm/opportunities'))
    expect(list.items.length).toBeGreaterThan(0)
    for (const item of list.items) CrmOpportunitySchema.parse(preview(`/api/v1/crm/opportunities/${item.id}`))
    CrmDashboardSchema.parse(preview('/api/v1/crm/dashboard'))
  })
})

describe('crm story fixtures', () => {
  it('holds opportunities and dashboard blocks in the contract shape', () => {
    for (const item of [...opportunities, ...dashboardOpportunities]) CrmOpportunitySchema.parse(item)
    for (const row of sourcesBlock) CrmDashboardSourceSchema.parse(row)
    for (const row of agentsBlock) CrmDashboardAgentRowSchema.parse(row)
  })
})

import { describe, expect, it, vi } from 'vitest'
import manifest from '../manifest'
import { inboxSidebar } from '../sidebar'
import { flatSidebar } from '../../../composables/nav/flatSidebar'
import { inboxConversationKpiFilters } from '../../../utils/inboxKpis'
import type { AppSearchApi, AppSidebarRoute } from '../../types'

const route = (path: string, query: Record<string, unknown> = {}): AppSidebarRoute => ({ path, query })
const activeRows = (current: AppSidebarRoute) => inboxSidebar.rows.filter(item => item.active(current)).map(item => item.id)

describe('the inbox sidebar menu', () => {
  it('is wired into the manifest with the pinned new-campaign link and one row per destination', () => {
    expect(manifest.sidebar).toBe(inboxSidebar)
    expect(manifest.contextLinks?.('/inbox').find(link => link.id === inboxSidebar.create)).toMatchObject({
      pinned: true,
      to: '/inbox/campaigns/new',
      capability: 'inbox.campaigns.manage',
      feature: 'inbox.campaigns',
    })
    expect(inboxSidebar.rows.map(item => [item.id, item.capability, item.to, item.section?.id])).toEqual([
      ['inbox-conversations', 'inbox.conversations.read', { path: '/inbox' }, 'inbox-work'],
      ['inbox-unassigned', 'inbox.conversations.read', { path: '/inbox', query: { state: 'open', assignee: 'unassigned' } }, 'inbox-work'],
      ['inbox-mine', 'inbox.conversations.read', { path: '/inbox', query: { state: 'open', assignee: 'me' } }, 'inbox-work'],
      ['inbox-orders', 'inbox.conversations.read', { path: '/inbox/orders' }, 'inbox-work'],
      ['inbox-campaigns', 'inbox.campaigns.manage', { path: '/inbox/campaigns' }, 'inbox-outreach'],
      ['inbox-audiences', 'inbox.campaigns.manage', { path: '/inbox/campaigns/audiences' }, 'inbox-outreach'],
      ['inbox-templates', 'inbox.templates.manage', { path: '/inbox/templates' }, 'inbox-outreach'],
      ['inbox-flows', 'inbox.flows.manage', { path: '/inbox/flows' }, 'inbox-outreach'],
      ['inbox-canned-replies', 'inbox.settings.manage', { path: '/inbox/canned-replies' }, 'inbox-tools'],
      ['inbox-catalog', 'inbox.catalog.manage', { path: '/inbox/catalog' }, 'inbox-tools'],
      ['inbox-rules', 'inbox.automation.manage', { path: '/inbox/rules' }, 'inbox-tools'],
      ['inbox-reports', 'inbox.reports.read', { path: '/inbox/reports' }, 'inbox-insight'],
      ['inbox-settings', 'inbox.settings.manage', { path: '/settings/apps/inbox' }, 'inbox-settings'],
    ])
  })

  it('shows an agent only the rows their capabilities and the route rules open', () => {
    const idsFor = (...caps: string[]) => flatSidebar({
      menu: inboxSidebar,
      route: route('/inbox'),
      canOpen: capability => caps.includes(capability),
      create: null,
      counts: {},
      recents: [],
      translate: key => key,
    }).sections.flatMap(section => section.items.map(item => item.id))

    const agent = flatSidebar({
      menu: inboxSidebar,
      route: route('/inbox'),
      canOpen: capability => capability === 'inbox.conversations.read',
      create: null,
      counts: {},
      recents: [],
      translate: key => key,
    })
    expect(agent.actions).toEqual([])
    expect(agent.sections.flatMap(section => section.items.map(item => item.id))).toEqual(['inbox-conversations', 'inbox-unassigned', 'inbox-mine', 'inbox-orders'])
    expect(idsFor('inbox.channels.manage')).toEqual(['inbox-templates', 'inbox-flows', 'inbox-settings'])
    expect(idsFor('inbox.templates.manage')).toEqual(['inbox-templates'])
    expect(idsFor('inbox.flows.manage')).toEqual(['inbox-flows'])
    expect(idsFor('inbox.settings.manage')).toEqual(['inbox-canned-replies', 'inbox-settings'])
    expect(idsFor('inbox.catalog.manage')).toEqual(['inbox-catalog'])
    expect(idsFor('inbox.automation.manage')).toEqual(['inbox-rules', 'inbox-settings'])
    expect(idsFor('inbox.conversations.assign')).toEqual(['inbox-settings'])
  })

  it('lights one row per inbox destination, an open conversation keeping its queue', () => {
    expect(activeRows(route('/inbox'))).toEqual(['inbox-conversations'])
    expect(activeRows(route('/inbox/', { state: 'pending' }))).toEqual(['inbox-conversations'])
    expect(activeRows(route('/inbox/12/contact'))).toEqual(['inbox-conversations'])
    expect(activeRows(route('/inbox', { assignee: 'unassigned' }))).toEqual(['inbox-unassigned'])
    expect(activeRows(route('/inbox/12', { assignee: 'me' }))).toEqual(['inbox-mine'])
    expect(activeRows(route('/inbox/orders'))).toEqual(['inbox-orders'])
    expect(activeRows(route('/inbox/campaigns/new'))).toEqual(['inbox-campaigns'])
    expect(activeRows(route('/inbox/campaigns/7'))).toEqual(['inbox-campaigns'])
    expect(activeRows(route('/inbox/campaigns/audiences/3'))).toEqual(['inbox-audiences'])
    expect(activeRows(route('/inbox/templates'))).toEqual(['inbox-templates'])
    expect(activeRows(route('/inbox/templates/channels/1/new'))).toEqual(['inbox-templates'])
    expect(activeRows(route('/inbox/flows'))).toEqual(['inbox-flows'])
    expect(activeRows(route('/inbox/flows/channels/1/5'))).toEqual(['inbox-flows'])
    expect(activeRows(route('/inbox/flows/5'))).toEqual(['inbox-flows'])
    expect(activeRows(route('/inbox/canned-replies'))).toEqual(['inbox-canned-replies'])
    expect(activeRows(route('/inbox/canned-replies/9/edit'))).toEqual(['inbox-canned-replies'])
    expect(activeRows(route('/inbox/catalog/3/items/9'))).toEqual(['inbox-catalog'])
    expect(activeRows(route('/inbox/rules/4'))).toEqual(['inbox-rules'])
    expect(activeRows(route('/inbox/reports/templates'))).toEqual(['inbox-reports'])
    expect(activeRows(route('/settings/apps/inbox'))).toEqual(['inbox-settings'])
    expect(activeRows(route('/settings/apps/inbox', { tab: 'channels' }))).toEqual(['inbox-settings'])
    expect(activeRows(route('/settings/apps/inbox/channels/1'))).toEqual(['inbox-settings'])
    expect(activeRows(route('/settings/apps/inbox/working-hours'))).toEqual(['inbox-settings'])
  })

  it('counts the open queues with limit=1 totals of the same queries the rows open', async () => {
    const api = vi.fn()
      .mockResolvedValueOnce({ items: [], total: 4 })
      .mockResolvedValueOnce({ items: [], total: 9 })
    const loader = inboxSidebar.counts![0]!
    expect(loader.capability).toBe('inbox.conversations.read')
    expect(loader.queryKey[0]).toBe('inbox')
    expect(await loader.load(api as unknown as AppSearchApi)).toEqual({ 'inbox-unassigned': 4, 'inbox-mine': 9 })
    expect(api).toHaveBeenCalledWith('/api/v1/inbox/conversations', expect.objectContaining({ query: { state: 'open', assignee: 'unassigned', limit: 1 } }))
    expect(api).toHaveBeenCalledWith('/api/v1/inbox/conversations', expect.objectContaining({ query: { state: 'open', assignee: 'me', limit: 1 } }))
  })

  it('asks for the two open queues under the key the conversation KPI tiles read', () => {
    // A conversations page with no scope filter builds these exact filters; the caller appends its owner to both keys,
    // so the page and the menu share one request pair instead of asking twice.
    const filters = inboxConversationKpiFilters({})
    expect(inboxSidebar.counts![0]!.queryKey).toEqual(['inbox', 'conversations', 'queues', filters.unassigned, filters.mine])
  })

  it('counts campaigns and audiences only behind the campaigns capability and sub-feature', async () => {
    const api = vi.fn()
      .mockResolvedValueOnce({ items: [], total: 6 })
      .mockResolvedValueOnce({ items: [], total: 2 })
    const loader = inboxSidebar.counts![1]!
    expect([loader.capability, loader.feature]).toEqual(['inbox.campaigns.manage', 'inbox.campaigns'])
    expect(await loader.load(api as unknown as AppSearchApi)).toEqual({ 'inbox-campaigns': 6, 'inbox-audiences': 2 })
    expect(api).toHaveBeenCalledWith('/api/v1/inbox/audiences', expect.objectContaining({ query: { limit: 1 } }))
  })
})

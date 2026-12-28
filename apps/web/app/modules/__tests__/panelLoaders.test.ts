import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { AppSearchApi, AppSidebarMenu } from '../types'

const evaluations = { contracts: 0 }

beforeEach(() => {
  vi.resetModules()
  evaluations.contracts = 0
  vi.doMock('@liwan/contracts', async importOriginal => {
    evaluations.contracts += 1
    return importOriginal()
  })
})

afterEach(() => {
  vi.doUnmock('../helpdesk/appCardLoaders')
})

async function sidebars(): Promise<AppSidebarMenu[]> {
  return Promise.all([
    import('../appointments/sidebar').then(module => module.appointmentsSidebar),
    import('../crm/sidebar').then(module => module.crmSidebar),
    import('../customers/sidebar').then(module => module.customersSidebar),
    import('../helpdesk/sidebar').then(module => module.helpdeskSidebar),
    import('../inbox/sidebar').then(module => module.inboxSidebar),
    import('../meetings/sidebar').then(module => module.meetingsSidebar),
    import('../pmo/sidebar').then(module => module.projectsSidebar),
    import('../products/sidebar').then(module => module.productsSidebar),
    import('../sales/sidebar').then(module => module.salesSidebar),
    import('../subscriptions/sidebar').then(module => module.subscriptionsSidebar),
  ])
}

describe('deferred application panel providers', () => {
  it('exposes synchronous sidebar routes and count keys without evaluating response schemas', async () => {
    const menus = await sidebars()
    expect(menus.every(menu => menu.rows.length > 0 && menu.counts!.every(count => count.queryKey.length > 0))).toBe(true)
    expect(evaluations.contracts).toBe(0)

    const api = vi.fn().mockResolvedValue({ total: 17 })
    expect(await menus[2]!.counts![0]!.load(api as unknown as AppSearchApi)).toEqual({ customers: 17 })
    expect(evaluations.contracts).toBe(1)
    expect(api).toHaveBeenCalledWith('/api/v1/customers', expect.objectContaining({ query: { limit: 1 }, schema: expect.anything() }))
  })

  it('keeps scoped sidebar requests and projections after the deferred implementation loads', async () => {
    const [appointments, crm, , helpdesk, inbox, meetings, projects] = await sidebars()
    const api = vi.fn(async (url: string) => {
      if (url.endsWith('/helpdesk/summary')) return { open: 8, unassigned: 3, mine: 5 }
      if (url.endsWith('/conversations/counts')) return { open: 9, pending: 2, unassigned: 4, mine: 5 }
      if (url.endsWith('/projects/summary')) return { project_count: 6, status_counts: [{ status: 'at_risk', count: 2 }, { status: 'off_track', count: 1 }, { status: 'on_track', count: 3 }] }
      if (url.endsWith('/tasks/summary')) return { open: 7 }
      return { items: [], total: 12 }
    }) as unknown as AppSearchApi

    expect(await appointments!.counts![0]!.load(api)).toEqual({ 'appointments-bookings': 12 })
    expect(api).toHaveBeenCalledWith('/api/v1/appointments/bookings', expect.objectContaining({ query: { from: expect.stringMatching(/^\d{4}-\d{2}-\d{2}$/), to: expect.any(String), limit: 1 } }))
    expect(await crm!.counts![1]!.load(api)).toEqual({ 'crm-imports': 12 })
    expect(crm!.counts![1]!.feature).toBe('crm.import')
    expect(await helpdesk!.counts![0]!.load(api)).toEqual({ 'helpdesk-tickets': 8, 'helpdesk-unassigned': 3, 'helpdesk-mine': 5 })
    expect(inbox!.counts![0]!.queryKey).toEqual(['inbox', 'conversations', 'counts', {}])
    expect(await inbox!.counts![0]!.load(api)).toEqual({ 'inbox-open': 9, 'inbox-pending': 2, 'inbox-unassigned': 4, 'inbox-mine': 5 })
    expect(await inbox!.counts![1]!.load(api)).toEqual({ 'inbox-campaigns': 12, 'inbox-audiences': 12 })
    expect(await meetings!.counts![0]!.load(api)).toEqual({ meetings: 12, 'meeting-followup': 12, 'meeting-series': 12 })
    expect(await projects!.counts![0]!.load(api)).toEqual({ projects: 6, 'projects-attention': 3 })
    expect(await projects!.counts![1]!.load(api)).toEqual({ tasks: 7 })
    expect(api).toHaveBeenCalledWith('/api/v1/tasks/summary', expect.objectContaining({ query: { assignee: 'me' } }))
  })

  it('keeps inbox and meetings figures synchronous while deferring their response schemas', async () => {
    const [{ inboxAppCard }, { meetingsAppCard }] = await Promise.all([import('../inbox/appCard'), import('../meetings/appCard')])
    expect(evaluations.contracts).toBe(0)
    const api = vi.fn().mockResolvedValue({ items: [], total: 14 }) as unknown as AppSearchApi
    for (const card of [inboxAppCard, meetingsAppCard]) {
      for (const figure of card.figures!) expect(figure.select(await figure.load(api))).toBe(14)
    }
    expect(evaluations.contracts).toBe(1)
    expect(api).toHaveBeenCalledWith('/api/v1/inbox/conversations', expect.objectContaining({ query: { state: 'open', assignee: 'unassigned', limit: 1 } }))
    expect(api).toHaveBeenCalledWith('/api/v1/meetings/resolutions', expect.objectContaining({ query: { mine: true, state: 'active', limit: 1 } }))
  })

  it('defers ticket search implementation without changing pagination or search results', async () => {
    let searchEvaluations = 0
    vi.doMock('../helpdesk/appCardLoaders', async importOriginal => {
      searchEvaluations += 1
      return importOriginal()
    })
    const { searchTickets } = await import('../helpdesk/appCard')
    expect(searchEvaluations).toBe(0)
    const api = vi.fn().mockResolvedValue({ total: 1, items: [{ id: 27, number: 'T-27', subject: 'Printer', stage: { name: 'Open' } }] })
    expect(await searchTickets(api as unknown as AppSearchApi, 'Printer', 10)).toEqual({
      total: 1, rows: [{ id: 27, label: 'T-27 · Printer', to: '/helpdesk/27', caption: 'Open' }],
    })
    expect(searchEvaluations).toBe(1)
    expect(api).toHaveBeenCalledWith('/api/v1/helpdesk/tickets', expect.objectContaining({ query: { q: 'Printer', state: 'all', limit: 10, offset: 10 } }))
  })
})

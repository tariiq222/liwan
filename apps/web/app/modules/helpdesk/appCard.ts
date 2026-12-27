import { HelpdeskTicketPageSchema } from '@liwan/contracts'
import type { AppCard, AppSearchApi } from '../types'
import { helpdeskSummary } from './summary'

const READ = 'helpdesk.tickets.read'

/** The agent's queue at a glance: what is open and what is unassigned. */
export const helpdeskAppCard: AppCard = {
  category: 'team',
  plan: 'addon',
  surface: 'coral',
  figures: [
    { labelKey: 'launcher.figures.helpdesk.open', capability: READ, ...helpdeskSummary(response => response.open) },
    { labelKey: 'launcher.figures.helpdesk.unassigned', capability: READ, ...helpdeskSummary(response => response.unassigned) },
  ],
}

/** The palette finds a ticket by its number or subject. */
export async function searchTickets(api: AppSearchApi, q: string, offset = 0): Promise<{ total: number; rows: { id: number; label: string; to: string; caption?: string }[] }> {
  const page = await api('/api/v1/helpdesk/tickets', {
    query: { q, state: 'all', limit: 10, offset }, schema: HelpdeskTicketPageSchema,
  })
  return {
    total: page.total,
    rows: page.items.map(ticket => ({
      id: ticket.id, label: `${ticket.number} · ${ticket.subject}`, to: `/helpdesk/${ticket.id}`, caption: ticket.stage.name,
    })),
  }
}

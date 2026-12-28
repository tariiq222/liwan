import { HelpdeskTicketPageSchema } from '@liwan/contracts'
import type { AppSearchApi } from '../types'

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

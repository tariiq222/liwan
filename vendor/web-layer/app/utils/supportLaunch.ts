/** Browser-only hand-off. Authority is always rechecked by the broker; these guards only protect this view's lifecycle. */
export type SupportLaunchContext = { workspaceId: string; hydrated: boolean; canRead: boolean; canEnter: boolean }
export type SupportLaunchPhase = 'idle' | 'issuing' | 'transferring' | 'failed'
type Ticket = { token: string; host: string }
const UUID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/
const DNS_HOST = /^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+$/
export function supportLaunchAllowed(context: SupportLaunchContext): boolean {
  return context.hydrated && context.canRead && context.canEnter && UUID.test(context.workspaceId)
}
export function validSupportReason(reason: string): boolean {
  const trimmed = reason.trim()
  return trimmed.length > 0 && trimmed.length <= 500 && !/[\u0000-\u001f\u007f-\u009f]/.test(trimmed)
}
export function supportEntryAction(host: string): string {
  if (typeof host !== 'string' || host.length > 253 || !DNS_HOST.test(host) || /^[0-9.]+$/.test(host)) throw new Error('support_destination_invalid')
  return `https://${host}/api/auth/support/enter`
}
function parseTicket(value: unknown): Ticket {
  if (!value || typeof value !== 'object') throw new Error('support_response_invalid')
  const { token, host } = value as Partial<Ticket>
  if (typeof token !== 'string' || token.length === 0 || token.length > 2048 || /[\u0000-\u0020\u007f-\u009f]/.test(token) || typeof host !== 'string') throw new Error('support_response_invalid')
  supportEntryAction(host)
  return { token, host }
}
/** The ticket exists only in the outgoing POST body; no application state or URL carries it. */
export function submitSupportEntry(ticket: Ticket, ownerDocument: Document): void {
  const form = ownerDocument.createElement('form')
  form.action = supportEntryAction(ticket.host)
  form.method = 'POST'
  form.enctype = 'application/x-www-form-urlencoded'
  form.target = '_self'
  form.hidden = true
  const field = ownerDocument.createElement('input')
  field.type = 'hidden'
  field.name = 'token'
  field.value = ticket.token
  form.append(field)
  ownerDocument.body.append(form)
  try { form.submit() } finally { form.remove() }
}
export function createSupportLaunch(dependencies: {
  context: () => SupportLaunchContext
  issue: (body: { workspace_id: string; reason: string }) => Promise<unknown>
  submit: (ticket: Ticket) => void
  phase: (phase: SupportLaunchPhase) => void
}) {
  let generation = 0
  let active = true
  let busy = false
  function invalidate() { generation++; busy = false; if (active) dependencies.phase('idle') }
  return {
    invalidate,
    dispose() { active = false; generation++; busy = false },
    async start(reason: string): Promise<void> {
      const context = { ...dependencies.context() }
      if (!active || busy || !supportLaunchAllowed(context) || !validSupportReason(reason)) return
      const current = ++generation
      busy = true
      dependencies.phase('issuing')
      const stillCurrent = () => {
        const latest = dependencies.context()
        return active && generation === current && supportLaunchAllowed(latest) && latest.workspaceId === context.workspaceId
      }
      try {
        const response = await dependencies.issue({ workspace_id: context.workspaceId, reason: reason.trim() })
        if (!stillCurrent()) return
        const ticket = parseTicket(response)
        dependencies.phase('transferring')
        dependencies.submit(ticket)
        // Keep the view locked while the browser navigates. A ticket must never be submitted twice.
      } catch {
        if (stillCurrent()) { busy = false; dependencies.phase('failed') }
      }
    },
  }
}

// The client's quick read of a workspace address before it asks the server. The full rule, including the reserved
// names, lives in packages/commercial-contracts/src/workspace-slug.ts and is enforced by the control plane; this file
// only avoids a round trip for an address that cannot be valid and proposes one from what the visitor already typed.

const SHAPE = /^[a-z0-9](?:[a-z0-9]|-(?!-))*[a-z0-9]$/
const MIN = 3
const MAX = 30
/** Consumer/free-mail provider labels never auto-filled as a company workspace slug. */
const CONSUMER_MAIL_DOMAINS = new Set([
  'gmail', 'googlemail', 'outlook', 'hotmail', 'live', 'msn', 'yahoo', 'icloud', 'me', 'proton', 'protonmail',
])

export function workspaceSlugShapeOk(slug: string): boolean {
  return slug.length >= MIN && slug.length <= MAX && SHAPE.test(slug) && !/^[0-9]+$/.test(slug)
}

function asSlug(words: string): string {
  return words.toLowerCase().replace(/[^a-z0-9]+/g, '-').replace(/^-+|-+$/g, '').slice(0, MAX).replace(/-+$/, '')
}

/** A first address: the Latin words of the company name, else a non-consumer email domain's first label, else nothing. */
export function suggestWorkspaceSlug(companyName: string, email: string): string {
  const fromName = asSlug(companyName)
  if (workspaceSlugShapeOk(fromName)) return fromName
  const parts = email.trim().toLowerCase().split('@')
  if (parts.length !== 2) return ''
  const labels = parts[1]!.split('.').filter(Boolean)
  const nonTld = labels.length > 1 ? labels.slice(0, -1) : labels
  if (!labels[0] || nonTld.some(label => CONSUMER_MAIL_DOMAINS.has(label))) return ''
  const fromDomain = asSlug(labels[0])
  return workspaceSlugShapeOk(fromDomain) ? fromDomain : ''
}

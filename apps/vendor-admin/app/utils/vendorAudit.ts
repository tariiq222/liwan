import type { AuditEvent } from '@liwan/commercial-contracts'

const KNOWN_ACTORS = new Set(['operator', 'anonymous', 'system', 'shared-worker'])

/** How an actor is shown: an account name when known, a named system actor, or the raw id of a former account. */
export function auditActor(event: Pick<AuditEvent, 'actor' | 'actor_name'>): { kind: 'name'; name: string } | { kind: 'system'; key: string } | { kind: 'legacy'; id: string } | { kind: 'raw'; id: string } {
  if (event.actor_name) return { kind: 'name', name: event.actor_name }
  if (KNOWN_ACTORS.has(event.actor)) return { kind: 'system', key: event.actor }
  if (event.actor.startsWith('legacy-uid:')) return { kind: 'legacy', id: event.actor.slice('legacy-uid:'.length) }
  return { kind: 'raw', id: event.actor }
}

/** The actor as a line of text: the account name, a named system actor, a former account or the raw id. */
export function auditActorLabel(event: Pick<AuditEvent, 'actor' | 'actor_name'>, t: (key: string) => string): string {
  const actor = auditActor(event)
  if (actor.kind === 'name') return actor.name
  if (actor.kind === 'system') return t(`vendor.audit.actors.${actor.key}`)
  return actor.kind === 'legacy' ? `${t('vendor.audit.actors.legacy')} ${actor.id}` : actor.id
}

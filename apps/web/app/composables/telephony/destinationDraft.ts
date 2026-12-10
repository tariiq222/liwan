import type {
  TelephonyAnnouncement,
  TelephonyDestination,
  TelephonyDestinationType,
  TelephonyDestinationWrite,
  TelephonyExtension,
  TelephonyExtensionRef,
} from '@liwan/contracts'

/** `none` is a DID number that routes nowhere; a queue's no-answer destination never offers it. */
export type DestinationChoice = TelephonyDestinationType | 'none'

/** The editable form of a destination: every target keeps its own value while the reader switches between types. */
export interface DestinationDraft {
  type: DestinationChoice
  extensionId: string
  queueId: string
  announcement: TelephonyAnnouncement
  number: string
}

export interface DestinationItem { value: string; label: string }

export function destinationDraft(destination: TelephonyDestination | null, empty: DestinationChoice = 'none'): DestinationDraft {
  return {
    type: destination?.type ?? empty,
    extensionId: destination?.extension ? String(destination.extension.id) : '',
    queueId: destination?.queue ? String(destination.queue.id) : '',
    announcement: destination?.announcement ?? 'unavailable',
    number: destination?.number ?? '',
  }
}

/** Whether the chosen type still lacks its target. */
export function destinationIncomplete(draft: DestinationDraft): boolean {
  if (draft.type === 'extension') return !draft.extensionId
  if (draft.type === 'queue') return !draft.queueId
  if (draft.type === 'external') return !draft.number.trim()
  return false
}

/** The write form: only the member matching the type travels. Call it on a complete draft. */
export function destinationWrite(draft: DestinationDraft & { type: TelephonyDestinationType }): TelephonyDestinationWrite {
  if (draft.type === 'extension') return { type: 'extension', extensionId: Number(draft.extensionId) }
  if (draft.type === 'queue') return { type: 'queue', queueId: Number(draft.queueId) }
  if (draft.type === 'announcement') return { type: 'announcement', announcement: draft.announcement }
  if (draft.type === 'external') return { type: 'external', number: draft.number.trim() }
  return { type: 'hangup' }
}

export const extensionLabel = (number: string, userName: string | null | undefined) => (userName ? `${number} · ${userName}` : number)

/** Active extensions, plus the ones a record already names so a stored choice never disappears from its select. */
export function extensionItems(extensions: TelephonyExtension[], referenced: TelephonyExtensionRef[]): DestinationItem[] {
  const named = new Set(referenced.map(ref => ref.id))
  const items = extensions
    .filter(extension => extension.active || named.has(extension.id))
    .map(extension => ({ value: String(extension.id), label: extensionLabel(extension.number, extension.user?.name) }))
  const listed = new Set(extensions.map(extension => extension.id))
  for (const ref of referenced) {
    if (listed.has(ref.id)) continue
    listed.add(ref.id)
    items.push({ value: String(ref.id), label: extensionLabel(ref.number, ref.userName) })
  }
  return items
}

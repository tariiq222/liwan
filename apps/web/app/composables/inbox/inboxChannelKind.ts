import type { InboxChannelKind } from '@liwan/contracts'

/** The brand icon of a channel kind: a local SVG in currentColor, never fetched at runtime (DESIGN.md). */
export const CHANNEL_KIND_ICON: Record<InboxChannelKind, string> = {
  whatsapp: 'i-liwan-whatsapp',
  tiktok: 'i-liwan-tiktok',
}

/** The module that switches each kind: a channel sends only while it is writable. */
export const CHANNEL_KIND_FEATURE: Record<InboxChannelKind, string> = {
  whatsapp: 'inbox.whatsapp',
  tiktok: 'inbox.tiktok',
}

/** The one question the UI asks about a kind: WhatsApp-only features (orders, forms, automatic opportunities) show for it alone. */
export const isWhatsAppChannel = (kind: InboxChannelKind | null | undefined): boolean => kind === 'whatsapp'

/** The translated name of a channel kind, wherever the UI names one (a list row, a header, a settings field). */
export const channelKindLabelKey = (kind: InboxChannelKind) => `inbox.channelKinds.${kind}`

export type InboxChannelTab = 'details' | 'health' | 'profile' | 'templates' | 'automation' | 'shortcuts' | 'import'

// A WhatsApp number is read through Meta: its number health, its business profile and its templates. A TikTok account
// has none of those: it has its own automation, its suggested questions and chat prompts, and its history import (D10, D11).
const WHATSAPP_TABS: readonly InboxChannelTab[] = ['details', 'health', 'profile', 'templates']
const TIKTOK_TABS: readonly InboxChannelTab[] = ['details', 'automation', 'shortcuts', 'import']

/** The sections of a channel page: they follow the kind, never a second page per kind. */
export function channelTabs(kind: InboxChannelKind): readonly InboxChannelTab[] {
  return kind === 'tiktok' ? TIKTOK_TABS : WHATSAPP_TABS
}

/** The route of one section: the details are the channel page itself, templates live under /inbox/templates, and the others live below the channel page. */
export function channelTabPath(channelId: number, tab: InboxChannelTab): string {
  if (tab === 'templates') return `/inbox/templates/channels/${channelId}`
  const base = `/settings/apps/inbox/channels/${channelId}`
  return tab === 'details' ? base : `${base}/${tab}`
}

/** What the viewer holds: a kind's sections need its module, templates and automation a capability of their own too. */
export interface InboxChannelTabAccess {
  whatsapp: boolean
  tiktok: boolean
  automation: boolean
  canTemplates: boolean
  canChannels: boolean
  canAutomation: boolean
}

/** The sections of a channel that both its kind and the viewer's capabilities and features offer. */
export function visibleChannelTabs(kind: InboxChannelKind, access: InboxChannelTabAccess): readonly InboxChannelTab[] {
  return channelTabs(kind).filter((tab) => {
    if (tab === 'templates') return access.whatsapp && (access.canTemplates || access.canChannels)
    if (tab === 'automation') return access.automation && access.canAutomation
    if (tab === 'health' || tab === 'profile') return access.whatsapp && access.canChannels
    if (tab === 'shortcuts' || tab === 'import') return access.tiktok && access.canChannels
    // The details page belongs to channel administration itself.
    return access.canChannels
  })
}

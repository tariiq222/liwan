import type { InboxChannel, InboxChannelConnection, InboxChannelWork } from '@liwan/contracts'

type ChannelProvider = InboxChannelConnection['provider']

/** The accounts a new channel may pick: only a connected one runs a channel. */
export const selectableAccounts = (accounts: readonly InboxChannelConnection[], provider?: ChannelProvider) => (
  accounts.filter(account => account.state === 'connected' && (!provider || account.provider === provider))
)

export function resetChannelConnection(accounts: readonly InboxChannelConnection[], current: string) {
  if (accounts.some(account => String(account.id) === current)) return current
  return accounts.length === 1 && accounts[0] ? String(accounts[0].id) : ''
}

/** What a picker shows for one account: its name, or the provider's id when it has none. */
export const connectionOptionLabel = (connection: Pick<InboxChannelConnection, 'label' | 'external_id'>) => connection.label || connection.external_id

/** The page of one account on the integrations settings. */
export const connectionPagePath = (id: number) => `/settings/integrations/connections/${id}`

/** Catalog and Forms are managed through Meta on a WhatsApp channel. */
export function channelCanManageMeta(channel: InboxChannel | InboxChannelWork): boolean {
  if (channel.kind !== 'whatsapp') return false
  if ('connection' in channel) return channel.connection.provider !== 'twilio' || channel.meta_connection?.state === 'connected'
  return channel.provider !== 'twilio' || channel.has_meta === true
}

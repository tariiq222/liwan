/**
 * Who a piece of vendor work is shown to: what needs the owner's approval, what needs the person who bills, and what belongs to the people who make deals.
 * The attention list and the tenants board both read this, so a role sees a deal's workflow in one place exactly when it sees it in the other.
 */
export type Audience = { billing: boolean; approve: boolean; deal: boolean }

export const audienceOf = (capabilities: readonly string[]): Audience => ({
  billing: capabilities.includes('vendor.billing.manage'),
  approve: capabilities.includes('vendor.deals.approve'),
  deal: capabilities.includes('vendor.subscriptions.manage'),
})

/** Whether the reader belongs to any of the three. */
export const inAnyAudience = ({ billing, approve, deal }: Audience) => billing || approve || deal

/**
 * Whether the reader sees the turn of a deal on the board. Whoever reads the agreements (`vendor.subscriptions.manage`) always could read their whole flow, so they see
 * every turn. Any other reader sees what the attention list shows them: approvals to approvers, invoices and transfer reviews to billers, what happens by itself to
 * anyone in an audience.
 */
export const seesTurn = ({ turn, next }: { turn: string; next: string }, audience: Audience) =>
  audience.deal || (turn === 'owner' ? audience.approve : turn === 'finance' ? audience.billing : turn === 'customer' ? next === 'pay' && audience.billing
    : turn === 'seller' ? false : inAnyAudience(audience))

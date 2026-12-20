/**
 * An order for an AI balance alone. It targets the configuration that already runs, so paying it delivers the balance and nothing else. Until it is paid
 * it delivered nothing and nobody owes it: it is voided when it falls due and never touches the account. The replacement of a rejected one is the same
 * order again, as the balance went back.
 */
export const isTopupOrder = (order: Record<string, any>): boolean => order.kind !== 'renewal' && order.target_revision_id === order.expected_applied_revision_id
/** The same in SQL; `order` is the alias or name of the `orders` row. */
export const topupOrderSql = (order: string) => `(${order}.kind<>'renewal' AND ${order}.target_revision_id IS NOT DISTINCT FROM ${order}.expected_applied_revision_id)`
/** Whether the invoice asks for such an order. `invoiceId` is a SQL expression. */
export const topupInvoiceSql = (invoiceId: string) => `EXISTS (SELECT 1 FROM invoices ti JOIN orders t ON t.id=ti.order_id WHERE ti.id=${invoiceId} AND ${topupOrderSql('t')})`

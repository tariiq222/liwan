import type { Product, ProductInvoicePolicy, ProductType } from '@liwan/contracts'

/**
 * Whether the product form offers the invoicing policy of goods: a saved product when its `invoice_policy` key is present
 * (the server sends it for goods only while the tenant delivers by picking, and leaves it out otherwise) and the form
 * still says goods. A new product is never asked: the server gives it the tenant's default, and the policy is changed on
 * the saved product.
 */
export function invoicePolicyOffered(product: Pick<Product, 'invoice_policy'> | null | undefined, type: ProductType): boolean {
  return !!product && product.invoice_policy !== undefined && type === 'goods'
}

/** The policy options in the order the select shows them; the values are the wire values. */
export const INVOICE_POLICIES: readonly ProductInvoicePolicy[] = ['ordered', 'delivered']

import { describe, expect, it } from 'vitest'
import { attentionKinds } from '../commercial/attention.js'
import { platformAttentionDetailSchema, platformAttentionInputSchema, platformAttentionItemSchema, platformAttentionKindSchema, platformAttentionSchema } from '../platform/read/attention.js'

const item = { kind: 'operation_failed', name: 'Customer', customer_id: null, workspace_id: null, operation_id: null, since: '2026-12-22T10:00:00Z', detail: 'upgrade' }
const BILLING_KINDS = ['past_due', 'refund_rejected', 'refund_not_sent', 'refund_unrecorded', 'bank_transfer_claimed', 'transfer_review_pending', 'form_payment_review']

describe('platform read contracts: attention', () => {
  it('splits every vendor kind into a technician kind or a billing kind', () => {
    expect([...platformAttentionKindSchema.options, ...BILLING_KINDS].sort()).toEqual([...attentionKinds].sort())
  })
  it('accepts the answer and refuses a billing kind, an invoice, counts and any extra key', () => {
    expect(platformAttentionSchema.safeParse({ items: [item], total: 1 }).success).toBe(true)
    for (const kind of BILLING_KINDS) expect(platformAttentionItemSchema.safeParse({ ...item, kind }).success, kind).toBe(false)
    expect(platformAttentionItemSchema.safeParse({ ...item, invoice_id: null }).success).toBe(false)
    expect(platformAttentionSchema.safeParse({ items: [], total: 0, counts: {} }).success).toBe(false)
  })
  it('keeps detail to one closed code', () => {
    for (const code of ['stale', '6', 'tenant.entitle', 'delete_cards:card_not_deleted', 'ECONNREFUSED']) expect(platformAttentionDetailSchema.safeParse(code).success, code).toBe(true)
    for (const text of ['smtp down', 'a@example.test', 'https://host/path', 'a.b.c', 'x'.repeat(129)]) expect(platformAttentionDetailSchema.safeParse(text).success, text).toBe(false)
  })
  it('takes no input', () => {
    expect(platformAttentionInputSchema.safeParse({}).success).toBe(true)
    expect(platformAttentionInputSchema.safeParse({ include_billing: true }).success).toBe(false)
  })
})

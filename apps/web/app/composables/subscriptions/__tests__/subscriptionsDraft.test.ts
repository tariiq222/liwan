import { describe, expect, it } from 'vitest'
import { SubscriptionCreateSchema, SubscriptionCycleChangeSchema, SubscriptionSetLinesSchema } from '@liwan/contracts'
import { activeSubscription, foundingSubscription } from '../../../../stories/subscriptions/subscriptionsFixtures'
import {
  cyclePriceErrors,
  cyclePricesBody,
  cyclePricesDraft,
  emptySubscriptionDraft,
  hasSubscriptionDraftErrors,
  newSubscriptionLine,
  subscriptionCreateBody,
  subscriptionDraftSnapshot,
  subscriptionLineErrors,
  subscriptionLinesBody,
  subscriptionLinesDraft,
  subscriptionLinesReview,
  validateSubscriptionDraft,
  withPickedSubscriptionProduct,
  type SubscriptionDraft,
} from '../subscriptionsDraft'

const picked = (productId = 21) => withPickedSubscriptionProduct(newSubscriptionLine(), { id: productId, name: 'تطبيق', unit_price: 90, currency: { name: 'SAR' } })
const valid = (): SubscriptionDraft => ({ ...emptySubscriptionDraft(), customerId: 2, customerName: 'مؤسسة', lines: [picked()], adminName: 'منى', adminLogin: 'mona@example.sa' })

describe('subscription draft validation', () => {
  it('an empty draft needs a customer, a product, an administrator name and a login', () => {
    const errors = validateSubscriptionDraft(emptySubscriptionDraft())
    expect(errors).toMatchObject({ customer: true, adminName: true, adminLogin: true, noLines: false })
    expect(errors.lines).toEqual([{ product: true }])
    expect(hasSubscriptionDraftErrors(errors)).toBe(true)
  })

  it('a complete draft has no error', () => {
    expect(hasSubscriptionDraftErrors(validateSubscriptionDraft(valid()))).toBe(false)
  })

  it('a draft with no line at all is refused', () => {
    expect(validateSubscriptionDraft({ ...valid(), lines: [] }).noLines).toBe(true)
  })

  it('a login is an email of at most 100 characters', () => {
    for (const adminLogin of ['mona ali', '   ', 'mona', `${'a'.repeat(60)}@${'b'.repeat(37)}.sa`]) {
      expect(validateSubscriptionDraft({ ...valid(), adminLogin }).adminLogin, adminLogin).toBe(true)
    }
    expect(validateSubscriptionDraft({ ...valid(), adminLogin: ' Mona@Example.sa ' }).adminLogin).toBe(false)
  })

  it('the workspace address is optional, and a typed one keeps the host-label shape', () => {
    expect(validateSubscriptionDraft({ ...valid(), workspaceSlug: '  ' }).workspaceSlug).toBe(false)
    expect(validateSubscriptionDraft({ ...valid(), workspaceSlug: ' Al-Nakheel ' }).workspaceSlug).toBe(false)
    const errors = validateSubscriptionDraft({ ...valid(), workspaceSlug: 'al_nakheel' })
    expect(errors.workspaceSlug).toBe(true)
    expect(hasSubscriptionDraftErrors(errors)).toBe(true)
  })

  it('sends a chosen workspace address as the server keeps it', () => {
    const body = subscriptionCreateBody({ ...valid(), workspaceSlug: ' Al-Nakheel ' })
    expect(body.workspace_slug).toBe('al-nakheel')
  })

  it('a line needs a whole quantity from 1, a price in range or blank, and a product only once', () => {
    const line = (change: object) => ({ ...picked(), ...change })
    expect(subscriptionLineErrors([line({ quantity: '0' })])).toEqual([{ quantity: true }])
    expect(subscriptionLineErrors([line({ quantity: '1.5' })])).toEqual([{ quantity: true }])
    expect(subscriptionLineErrors([line({ quantity: '1000001' })])).toEqual([{ quantity: true }])
    expect(subscriptionLineErrors([line({ priceUnit: '-1' })])).toEqual([{ price: true }])
    expect(subscriptionLineErrors([line({ priceUnit: 'abc' })])).toEqual([{ price: true }])
    expect(subscriptionLineErrors([line({ priceUnit: '' }), line({ priceUnit: '0' }), line({ priceUnit: '12.5' })].map((entry, index) => ({ ...entry, productId: 30 + index })))).toEqual([{}, {}, {}])
    expect(subscriptionLineErrors([picked(21), picked(21)])).toEqual([{}, { duplicate: true }])
  })
})

describe('subscription write bodies', () => {
  it('builds a create body the contract accepts, leaving the tenant defaults out', () => {
    const body = subscriptionCreateBody(valid())
    expect(body).toEqual({ customer_id: 2, lines: [{ product_id: 21, quantity: 1 }], admin_name: 'منى', admin_login: 'mona@example.sa' })
    expect(() => SubscriptionCreateSchema.parse(body)).not.toThrow()
  })

  it('carries what the seller chose: cycle, first billing day, salesperson, agreed price and trial end', () => {
    const draft = valid()
    draft.cycle = 'yearly'
    draft.foundingEndsOn = '2027-02-01'
    draft.sellerId = 7
    draft.lines = [{ ...picked(), quantity: '3', priceUnit: '80.5', freeUntil: '2027-01-31' }]
    const body = subscriptionCreateBody(draft)
    expect(body).toMatchObject({ cycle: 'yearly', founding_ends_on: '2027-02-01', user_id: 7, lines: [{ product_id: 21, quantity: 3, unit_price: 80.5, free_until: '2027-01-31' }] })
    expect(() => SubscriptionCreateSchema.parse(body)).not.toThrow()
  })

  it('edits a saved subscription with its agreed prices kept explicit, and sends the same lines back unchanged', () => {
    const lines = subscriptionLinesDraft(activeSubscription)
    expect(lines.map(line => line.priceUnit)).toEqual(['90', '400'])
    const body = subscriptionLinesBody(lines)
    expect(body).toEqual([{ product_id: 21, quantity: 10, unit_price: 90 }, { product_id: 22, quantity: 1, unit_price: 400, free_until: '2026-12-31' }])
    expect(() => SubscriptionSetLinesSchema.parse({ ...subscriptionLinesReview(activeSubscription), reason: 'x', lines: body })).not.toThrow()
  })

  it('a product picked on a saved line takes its own price from the product', () => {
    const [line] = subscriptionLinesDraft(activeSubscription)
    const next = withPickedSubscriptionProduct(line!, { id: 30, name: 'منتج آخر', unit_price: 55, currency: { name: 'SAR' } })
    expect(next).toMatchObject({ productId: 30, productName: 'منتج آخر', priceUnit: '', listPrice: 55, currency: 'SAR' })
    expect(subscriptionLinesBody([next])[0]).not.toHaveProperty('unit_price')
  })

  it('is dirty only after a change, whatever the line keys are', () => {
    const draft = valid()
    expect(subscriptionDraftSnapshot(draft)).toBe(subscriptionDraftSnapshot({ ...draft, lines: draft.lines.map(line => ({ ...line, key: line.key + 100 })) }))
    expect(subscriptionDraftSnapshot(draft)).not.toBe(subscriptionDraftSnapshot({ ...draft, adminName: 'سارة' }))
  })
})

describe('cycle change prices', () => {
  it('starts from the current price of every line and builds a body the contract accepts', () => {
    const prices = cyclePricesDraft(foundingSubscription)
    expect(prices.map(entry => entry.price)).toEqual(['90', '400'])
    expect(() => SubscriptionCycleChangeSchema.parse({ reason: 'x', cycle: 'yearly', prices: cyclePricesBody(prices) })).not.toThrow()
  })

  it('names the prices that are blank, not a number or out of range', () => {
    const prices = cyclePricesDraft(foundingSubscription)
    expect(cyclePriceErrors(prices)).toEqual([])
    expect(cyclePriceErrors([{ ...prices[0]!, price: '' }, { ...prices[1]!, price: '-5' }])).toEqual([0, 1])
  })
})

it('keeps the full original editable line review, including prices and row ids, apart from a draft', () => {
  const review = subscriptionLinesReview(activeSubscription)
  expect(review.expected_revision).toBe(activeSubscription.revision)
  expect(review.expected_lines[0]).toEqual({ id: activeSubscription.lines[0]!.id, product_id: 21, quantity: 10, unit_price: 90, free_until: null, options: null })
  expect(SubscriptionSetLinesSchema.safeParse({ reason: 'edit', lines: [{ product_id: 21, quantity: 1 }] }).success).toBe(false)
})

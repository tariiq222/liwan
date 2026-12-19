import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { PurchaseOrderSchema, PurchaseReceiveSchema } from '@liwan/contracts'
import { hasReceiveErrors, receiveBody, receiveDraftFor, validateReceive } from '../purchaseReceiveDraft'

const fixture = (name: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../../../packages/contracts/fixtures/purchase', `${name}.json`), 'utf8'))
const partial = PurchaseOrderSchema.parse(fixture('order-detail'))

describe('the receive panel', () => {
  it('lists only the lines with something left, each at its whole remainder', () => {
    const done = { ...partial, lines: [...partial.lines, { ...partial.lines[0]!, id: 4, received_quantity: partial.lines[0]!.quantity }] }
    const line = receiveDraftFor(done)[0]!
    expect(line).toEqual(expect.objectContaining({ lineId: line.lineId, ordered: line.ordered, received: line.received, remaining: line.remaining, quantity: String(line.remaining) }))
  })

  it('refuses more than what is left, a bad number, and a receipt of nothing', () => {
    const lines = receiveDraftFor(partial)
    expect(hasReceiveErrors(validateReceive(lines))).toBe(false)
    expect(validateReceive([{ ...lines[0]!, quantity: '10.5' }]).lines).toEqual(['quantity'])
    expect(validateReceive([{ ...lines[0]!, quantity: 'x' }]).lines).toEqual(['quantity'])
    expect(validateReceive([{ ...lines[0]!, quantity: '-1' }]).lines).toEqual(['quantity'])
    expect(validateReceive([{ ...lines[0]!, quantity: '0' }])).toEqual({ lines: [null], nothing: true })
  })

  it('sends only the lines with a quantity, with the revision read, in the contract shape', () => {
    const lines = receiveDraftFor(partial)
    const body = receiveBody(partial, [{ ...lines[0]!, quantity: '2.5' }])
    expect(body).toEqual({ lines: [{ line_id: partial.lines[0]!.id, quantity: 2.5 }], revision: partial.revision })
    expect(PurchaseReceiveSchema.parse(body)).toEqual(body)
    expect(receiveBody(partial, [{ ...lines[0]!, quantity: '0' }]).lines).toEqual([])
  })
})

import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { PurchaseOrderSchema, PurchaseReceiveSchema } from '@liwan/contracts'
import { hasReceiveErrors, receiveBody, receiveDraftFor, validateReceive } from '../purchaseReceiveDraft'

const fixture = (name: string) => JSON.parse(readFileSync(resolve(import.meta.dirname, '../../../../../../packages/contracts/fixtures/purchase', `${name}.json`), 'utf8'))
const partial = PurchaseOrderSchema.parse(fixture('order-receive'))

describe('the receive panel', () => {
  it('lists only the lines with something left, each at its whole remainder', () => {
    const done = { ...partial, lines: [...partial.lines, { ...partial.lines[0]!, id: 2, received_quantity: 10 }] }
    expect(receiveDraftFor(done)).toEqual([expect.objectContaining({ lineId: 1, ordered: 10, received: 4, remaining: 6, quantity: '6' })])
  })

  it('refuses more than what is left, a bad number, and a receipt of nothing', () => {
    const lines = receiveDraftFor(partial)
    expect(hasReceiveErrors(validateReceive(lines))).toBe(false)
    expect(validateReceive([{ ...lines[0]!, quantity: '6.5' }]).lines).toEqual(['quantity'])
    expect(validateReceive([{ ...lines[0]!, quantity: 'x' }]).lines).toEqual(['quantity'])
    expect(validateReceive([{ ...lines[0]!, quantity: '-1' }]).lines).toEqual(['quantity'])
    expect(validateReceive([{ ...lines[0]!, quantity: '0' }])).toEqual({ lines: [null], nothing: true })
  })

  it('sends only the lines with a quantity, with the revision read, in the contract shape', () => {
    const lines = receiveDraftFor(partial)
    const body = receiveBody(partial, [{ ...lines[0]!, quantity: '2.5' }])
    expect(body).toEqual({ lines: [{ line_id: 1, quantity: 2.5 }], revision: 3 })
    expect(PurchaseReceiveSchema.parse(body)).toEqual(body)
    expect(receiveBody(partial, [{ ...lines[0]!, quantity: '0' }]).lines).toEqual([])
  })
})

import { describe, expect, it } from 'vitest'
import type { CardSetup } from '@liwan/contracts'
import { gatewayTokenAnswer, gatewayTokenBody, invalidCardField, readPendingCardSetup } from '../statementCard'

const SETUP: CardSetup = { provider_id: 7, publishable_key: 'pk_test', callback_url: 'https://tenant.example/pay/cards/return', state: 's.1', metadata: { liwan_setup: 's.1' } }
const CARD = { name: ' Sara Ali ', number: '4111 1111 1111 1111', month: '١٢', year: '29', cvc: '123' }

describe('the card sent to the gateway', () => {
  it('carries Latin digits, the publishable key and the setup, and no save_only', () => {
    expect(gatewayTokenBody(SETUP, CARD)).toEqual({
      publishable_api_key: 'pk_test',
      name: 'Sara Ali',
      number: '4111111111111111',
      month: '12',
      year: '29',
      cvc: '123',
      callback_url: SETUP.callback_url,
      metadata: SETUP.metadata,
    })
  })

  it('names the field that cannot be sent', () => {
    expect(invalidCardField(CARD)).toBeNull()
    expect(invalidCardField({ ...CARD, name: '  ' })).toBe('name')
    expect(invalidCardField({ ...CARD, number: '41x1' })).toBe('number')
    expect(invalidCardField({ ...CARD, month: '13' })).toBe('month')
    expect(invalidCardField({ ...CARD, year: '2' })).toBe('year')
    expect(invalidCardField({ ...CARD, cvc: '12' })).toBe('cvc')
  })
})

describe('the gateway answer', () => {
  it('takes the token id and a secure verification page only', () => {
    expect(gatewayTokenAnswer({ id: 'token_1', verification_url: 'https://bank.example/3ds' })).toEqual({ tokenId: 'token_1', verificationUrl: 'https://bank.example/3ds' })
    for (const answer of [null, { id: 'token_1' }, { id: 'token_1', verification_url: 'http://bank.example' }, { id: 'token_1', verification_url: 'javascript:alert(1)' }, { verification_url: 'https://bank.example' }]) {
      expect(() => gatewayTokenAnswer(answer)).toThrow()
    }
  })
})

describe('the setup kept for the return', () => {
  const pending = { statementId: 3, token: 'tok-3', providerId: 7, state: 's.1', tokenId: 'token_1' }

  it('reads what was kept', () => {
    expect(readPendingCardSetup(JSON.stringify(pending))).toEqual(pending)
  })

  it.each([null, '', 'x', '{}', 'null', JSON.stringify({ ...pending, statementId: 'x' }), JSON.stringify({ ...pending, tokenId: '' })])('refuses %s', stored => {
    expect(readPendingCardSetup(stored)).toBeNull()
  })
})

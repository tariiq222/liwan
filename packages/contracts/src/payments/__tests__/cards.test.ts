import {
  CardFinishAnswerSchema,
  CardFinishSchema,
  CardSetupSchema,
  CardSetupStartSchema,
  SavedCardSchema,
} from '../index'

const START = { access_token: 'tok_abc', provider_id: 14, consent: true }
const SETUP = {
  provider_id: 14,
  publishable_key: 'pk_live_public_by_design',
  callback_url: 'https://tenant.example.test/pay/invoice/11?access_token=tok_abc',
  state: '7.14.1.20261222100000.20261222103000.' + 'a'.repeat(64),
  metadata: { liwan_setup: '7.14.1.20261222100000.20261222103000.' + 'a'.repeat(64) },
}
const FINISH = { access_token: 'tok_abc', provider_id: 14, state: SETUP.state, token_id: 'token_9d1c2e7a3b4f' }

describe('CardSetupStartSchema', () => {
  it('takes the consent only as the literal true', () => {
    expect(CardSetupStartSchema.parse(START)).toEqual(START)
    for (const consent of [false, 'true', 1, 'yes', null, undefined]) {
      expect(() => CardSetupStartSchema.parse({ ...START, consent })).toThrow()
    }
  })

  it('is strict and needs the token and the provider', () => {
    expect(() => CardSetupStartSchema.parse({ ...START, amount: 1 })).toThrow()
    expect(() => CardSetupStartSchema.parse({ ...START, access_token: '' })).toThrow()
    expect(() => CardSetupStartSchema.parse({ ...START, provider_id: 0 })).toThrow()
    expect(() => CardSetupStartSchema.parse({ access_token: 'tok_abc', provider_id: 14 })).toThrow()
  })
})

describe('CardSetupSchema', () => {
  it('carries what the browser sends the gateway, and no secret key or card data', () => {
    expect(CardSetupSchema.parse(SETUP)).toEqual(SETUP)
    expect(Object.keys(CardSetupSchema.shape).sort()).toEqual(['callback_url', 'metadata', 'provider_id', 'publishable_key', 'state'])
    expect(() => CardSetupSchema.parse({ ...SETUP, secret_key: 'sk_live_x' })).toThrow()
    expect(() => CardSetupSchema.parse({ ...SETUP, metadata: { liwan_setup: 'x', card: '4111' } })).toThrow()
    expect(() => CardSetupSchema.parse({ ...SETUP, callback_url: '/pay/invoice/11' })).toThrow()
  })
})

describe('CardFinishSchema', () => {
  it('is strict and needs the state and the gateway token id', () => {
    expect(CardFinishSchema.parse(FINISH)).toEqual(FINISH)
    expect(() => CardFinishSchema.parse({ ...FINISH, consent: true })).toThrow()
    expect(() => CardFinishSchema.parse({ ...FINISH, token_id: '' })).toThrow()
    expect(() => CardFinishSchema.parse({ ...FINISH, state: 'x'.repeat(257) })).toThrow()
    const { state: _state, ...withoutState } = FINISH
    expect(() => CardFinishSchema.parse(withoutState)).toThrow()
  })
})

describe('SavedCardSchema', () => {
  it('shows the brand and the last four digits only', () => {
    const card = { id: 5, brand: 'visa', last_four: '1111' }
    expect(CardFinishAnswerSchema.parse({ card })).toEqual({ card })
    expect(SavedCardSchema.parse(card)).toEqual(card)
    expect(() => SavedCardSchema.parse({ ...card, token_id: 'token_1' })).toThrow()
    expect(() => SavedCardSchema.parse({ ...card, last_four: '411111111111' })).toThrow()
    expect(() => SavedCardSchema.parse({ ...card, last_four: '11a1' })).toThrow()
    expect(() => CardFinishAnswerSchema.parse({ card, extra: 1 })).toThrow()
  })
})

import type { CardSetup } from '@liwan/contracts'
import { normalizeDigits } from '../utils/moneyInput'

/** The gateway's token endpoint: the only place the card's values are ever sent. */
export const MOYASAR_TOKENS_URL = 'https://api.moyasar.com/v1/tokens'

/** What the browser keeps while the payer is at their bank: never a card value. */
export const CARD_SETUP_STORAGE_KEY = 'liwan.payments.card-setup'

/** The card form's fields, as typed. They live in the form's state only. */
export interface CardDraft {
  name: string
  number: string
  month: string
  year: string
  cvc: string
}

export const emptyCardDraft = (): CardDraft => ({ name: '', number: '', month: '', year: '', cvc: '' })

/** The field that cannot be sent as typed, or null when the gateway can be asked. The gateway has the last word. */
export function invalidCardField(card: CardDraft): keyof CardDraft | null {
  const shapes: Record<keyof CardDraft, RegExp> = { name: /\S/, number: /^\d{12,19}$/, month: /^(0?[1-9]|1[0-2])$/, year: /^(\d{2}|\d{4})$/, cvc: /^\d{3,4}$/ }
  const values = cardValues(card)
  return (Object.keys(shapes) as (keyof CardDraft)[]).find(field => !shapes[field].test(values[field])) ?? null
}

/** The typed values with Latin digits and without the spaces a card number is read with. */
function cardValues(card: CardDraft): CardDraft {
  const digits = (value: string) => normalizeDigits(value).replace(/\s/g, '')
  return { name: card.name.trim(), number: digits(card.number), month: digits(card.month), year: digits(card.year), cvc: digits(card.cvc) }
}

/** The body the gateway takes: the card, the merchant's publishable key and this setup's state. */
export function gatewayTokenBody(setup: CardSetup, card: CardDraft) {
  return { publishable_api_key: setup.publishable_key, ...cardValues(card), callback_url: setup.callback_url, metadata: setup.metadata }
}

/** The gateway's token id and the bank check's page, or a throw when the answer is not usable. */
export function gatewayTokenAnswer(answer: unknown): { tokenId: string; verificationUrl: string } {
  const { id, verification_url: url } = (answer ?? {}) as { id?: unknown; verification_url?: unknown }
  if (typeof id !== 'string' || !id || typeof url !== 'string' || new URL(url).protocol !== 'https:') {
    throw new Error('The gateway answered without a secure verification page')
  }
  return { tokenId: id, verificationUrl: url }
}

/** What the return page needs to finish saving the card. */
export interface PendingCardSetup {
  statementId: number
  token: string
  providerId: number
  state: string
  tokenId: string
}

export function readPendingCardSetup(stored: string | null): PendingCardSetup | null {
  if (!stored) return null
  try {
    const value = JSON.parse(stored) as PendingCardSetup
    const texts = [value.token, value.state, value.tokenId]
    const ids = [value.statementId, value.providerId]
    return texts.every(text => typeof text === 'string' && text) && ids.every(id => Number.isSafeInteger(id) && id > 0) ? value : null
  } catch {
    return null
  }
}

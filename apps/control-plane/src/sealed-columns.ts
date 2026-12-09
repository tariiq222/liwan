import { totpBoxAad } from './admin-auth/crypto.js'
import { KEY_AAD as AI_PROVIDER_KEY_AAD } from './ai-provider/store.js'
import { paymentTokenAad, tokenDeletionAad } from './commercial/payment-token.js'

/** Where a box lives, and the AAD it is bound to (derived from the row's key). */
export type SealedColumn = { table: string; keyColumn: string; column: string; ring: 'admin' | 'paymentTokens'; aad: (key: string) => Buffer; outboxToken?: true }

/** Every source of sealed boxes the control plane can rotate. */
export const SEALED_COLUMNS: readonly SealedColumn[] = [
  { table: 'vendor_totp', keyColumn: 'account_id', column: 'secret_box', ring: 'admin', aad: key => totpBoxAad(Number(key)) },
  { table: 'ai_provider', keyColumn: 'id', column: 'api_key_sealed', ring: 'admin', aad: () => AI_PROVIDER_KEY_AAD },
  { table: 'payment_methods', keyColumn: 'id', column: 'provider_token', ring: 'paymentTokens', aad: paymentTokenAad },
  { table: 'commercial_outbox', keyColumn: 'id', column: 'payload', ring: 'paymentTokens', aad: tokenDeletionAad, outboxToken: true },
]

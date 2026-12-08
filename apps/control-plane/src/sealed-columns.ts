import { totpBoxAad } from './admin-auth/crypto.js'
import { KEY_AAD as AI_PROVIDER_KEY_AAD } from './ai-provider/store.js'

/** One column of sealed boxes: where it lives, and the AAD its boxes are bound to (derived from the row's key). */
export type SealedColumn = { table: string; keyColumn: string; column: string; aad: (key: string) => Buffer }

/** Every column the control plane seals under the admin keyring. A new sealed column is listed here, or `reseal` cannot rotate it. */
export const SEALED_COLUMNS: readonly SealedColumn[] = [
  { table: 'vendor_totp', keyColumn: 'account_id', column: 'secret_box', aad: key => totpBoxAad(Number(key)) },
  { table: 'ai_provider', keyColumn: 'id', column: 'api_key_sealed', aad: () => AI_PROVIDER_KEY_AAD },
]

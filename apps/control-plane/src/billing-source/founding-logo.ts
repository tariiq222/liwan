import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { SourceError, type SourceClient } from './client.js'
import type { FoundingLogo } from '../shared/founding-payload.js'

// The customer's logo for the founding payload. One attempt, outside any transaction: whatever fails, the workspace is founded without it.

/** The types a logo may have, with the bytes a file of that type starts with. Never SVG: it can carry script. */
const SIGNATURES: Record<FoundingLogo['contentType'], Buffer> = {
  'image/png': Buffer.from([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a]),
  'image/jpeg': Buffer.from([0xff, 0xd8, 0xff]),
}
const isLogoType = (value: string | null): value is FoundingLogo['contentType'] => value !== null && Object.hasOwn(SIGNATURES, value)

/** `none`: the customer has no logo, which is nothing to report. `reason` is a fixed class, safe to log. */
export type FoundingLogoResult = { state: 'none' } | { state: 'fetched'; logo: FoundingLogo } | { state: 'skipped'; reason: string }

export async function fetchFoundingLogo(client: Pick<SourceClient, 'getLogo'>, snapshot: SubscriptionSnapshot): Promise<FoundingLogoResult> {
  const address = snapshot.company_profile.logo_url
  if (address === null) return { state: 'none' }
  try {
    const { contentType, bytes } = await client.getLogo(String(snapshot.id), address)
    if (!isLogoType(contentType)) return { state: 'skipped', reason: 'unsupported_type' }
    const signature = SIGNATURES[contentType]
    if (!bytes.subarray(0, signature.length).equals(signature)) return { state: 'skipped', reason: 'type_mismatch' }
    return { state: 'fetched', logo: { contentType, dataBase64: bytes.toString('base64') } }
  } catch (error) {
    if (error instanceof SourceError) return { state: 'skipped', reason: error.code }
    throw error
  }
}

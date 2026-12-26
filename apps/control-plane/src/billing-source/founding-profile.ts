import type { z } from 'zod'
import { sharedOnboardingRequestSchema } from '@liwan/commercial-contracts'
import type { SubscriptionSnapshot } from '../events/catalogue.js'
import { foundingPayloadSchema, UNSENDABLE, type FoundingPayload, type FoundingProfile, type SupportAccount } from '../shared/founding-payload.js'

// What a subscription snapshot becomes when it founds a workspace: the onboarding request and the founding payload of the Odoo effect.
// Pure: no database, no network. Everything returned here passes the effect gate (tools/shared_saas_lifecycle/effect_schema.py), which
// answers a refused request like an unknown state, so a value the gate would refuse holds the row or is dropped by name before it is sent.

/** The one country a workspace is founded for; a customer without a country counts as it. */
const COUNTRY = 'SA'

const request = sharedOnboardingRequestSchema.shape
const supportAccount = foundingPayloadSchema.shape.supportAccount.shape
const profileFields = foundingPayloadSchema.shape.profile.unwrap().shape

/** The onboarding request without the request id and the catalog. `slug` is null when the seller chose no address. */
export type FoundingRequest = Omit<z.infer<typeof sharedOnboardingRequestSchema>, 'request_id' | 'catalog_version' | 'catalog_tier' | 'slug'> & { slug: string | null }
export type FoundingHeldCode = 'company_name_invalid' | 'admin_login_invalid' | 'admin_login_is_team' | 'country_unsupported' | 'workspace_slug_invalid'
export type FoundingInput = {
  input: FoundingRequest
  payload: FoundingPayload
  /** The names, never the values, of what the snapshot carried and the workspace is founded without. */
  dropped: (keyof FoundingProfile | 'adminName')[]
}

export const isSupportAccountName = (value: string): boolean => supportAccount.name.safeParse(value).success
export const isSupportAccountLogin = (value: string): boolean => supportAccount.login.safeParse(value).success

/** The text a request field accepts, trimmed as the request trims it, or undefined. */
function requestText(field: typeof request.name | typeof request.admin_name, value: string): string | undefined {
  const parsed = field.safeParse(value)
  return parsed.success && !UNSENDABLE.test(parsed.data) ? parsed.data : undefined
}

function foundingProfile({ company_profile: company }: SubscriptionSnapshot): { profile: FoundingProfile; dropped: (keyof FoundingProfile)[] } {
  const values: [keyof FoundingProfile, string | null | undefined][] = [
    ['legalName', company.legal_name], ['taxNumber', company.tax_number], ['commercialRegistration', company.commercial_registration],
    ['street', company.address?.street], ['city', company.address?.city], ['zip', company.address?.postal_code],
    ['phone', company.phone], ['email', company.email],
  ]
  const profile: FoundingProfile = {}
  const dropped: (keyof FoundingProfile)[] = []
  for (const [name, value] of values) {
    if (value == null) continue
    if (profileFields[name].safeParse(value).success) profile[name] = value
    else dropped.push(name)
  }
  return { profile, dropped }
}

export function foundingInput(snapshot: SubscriptionSnapshot, team: SupportAccount): FoundingInput | { held: FoundingHeldCode } {
  const name = requestText(request.name, snapshot.company_profile.name)
  if (name === undefined) return { held: 'company_name_invalid' }
  const login = request.admin_login.safeParse(snapshot.admin.login)
  if (!login.success) return { held: 'admin_login_invalid' }
  if (login.data.toLowerCase() === team.login) return { held: 'admin_login_is_team' }
  if ((snapshot.company_profile.address?.country_code ?? COUNTRY) !== COUNTRY) return { held: 'country_unsupported' }
  const slug = snapshot.workspace_slug == null ? null : request.slug.safeParse(snapshot.workspace_slug)
  if (slug && !slug.success) return { held: 'workspace_slug_invalid' }
  const adminName = requestText(request.admin_name, snapshot.admin.name)
  const { profile, dropped } = foundingProfile(snapshot)
  return {
    input: {
      name,
      // As in fulfillment.ts, the company's name stands in; the cut may split a surrogate pair, whose half goes with it.
      admin_name: adminName ?? name.slice(0, 120).replace(/\p{Cs}$/u, '').trim(),
      admin_login: login.data, slug: slug?.data ?? null, reason: `Found the workspace of Liwan subscription ${snapshot.id}`,
    },
    payload: { supportAccount: { name: team.name, login: team.login }, ...(Object.keys(profile).length ? { profile } : {}) },
    dropped: [...(adminName === undefined ? ['adminName' as const] : []), ...dropped],
  }
}

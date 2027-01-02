import type { RequestTypeCode } from '@liwan/contracts'

/** The LiwanOS capability to manage the workspace subscription. */
export const SUBSCRIPTION_CAPABILITY = 'settings.subscription.manage'

/**
 * Maps a LiwanOS user's real capabilities (liwan.access.service, /api/v1/me) to the
 * customer commercial capability set. One mapping used by the BFF (authoritative)
 * and by the shell navigation (display only).
 *
 *   subscription.manage + branches.manage + billing.read  ← settings.subscription.manage
 *       (held by the system_admin built-in role, and grantable to a custom role)
 *   subscription.read                                      ← any of the above OR access.users.read
 *       (a settings reader may see plan/usage; no mutations)
 *   tenant.delete                                          ← settings.company.vat.manage
 *       (deleting the whole workspace is the system administrator's alone: that capability is held by the system_admin role only,
 *       never by a custom role, unlike `settings.subscription.manage`; it adds nothing without that capability)
 *
 * The vendor support account reads the subscription and decides nothing about it: whatever it holds, only the two reads remain.
 */
export const CUSTOMER_COMMERCIAL_CAPABILITIES = ['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read', 'tenant.delete'] as const
export type CustomerCommercialCapability = (typeof CUSTOMER_COMMERCIAL_CAPABILITIES)[number]

const READ_CAPABILITIES: ReadonlySet<CustomerCommercialCapability> = new Set(['subscription.read', 'billing.read'])

/**
 * The vendor support account working in a customer's workspace. `/me` computes the role on the server and `vendor` wins
 * over any other role the account also holds.
 */
export function isVendorSupportSession(session: { role?: string } | null | undefined): boolean {
  return session?.role === 'vendor'
}

function capabilitiesHeldBy(liwanCapabilities: readonly string[] | undefined | null): CustomerCommercialCapability[] {
  const has = (c: string) => Array.isArray(liwanCapabilities) && liwanCapabilities.includes(c)
  if (has(SUBSCRIPTION_CAPABILITY)) {
    const commercial: CustomerCommercialCapability[] = ['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read']
    return has('settings.company.vat.manage') ? [...commercial, 'tenant.delete'] : commercial
  }
  if (has('access.users.read')) return ['subscription.read']
  return []
}

/** Takes the session's role with its capabilities, both required, so no caller can leave out who is asking. */
export function deriveCustomerCapabilities(session: { role: string | undefined; capabilities: readonly string[] | undefined | null }): CustomerCommercialCapability[] {
  const held = capabilitiesHeldBy(session.capabilities)
  return isVendorSupportSession(session) ? held.filter(capability => READ_CAPABILITIES.has(capability)) : held
}

/** The parts of the session the commercial capabilities depend on; a `MeSchema` read fills them all. */
export type CustomerSession = {
  role?: string
  capabilities?: readonly string[] | null
  /** `read_only` on `/me`; the shell's navigation identity keeps the same fact under `platform`. */
  read_only?: boolean
  is_root_company?: boolean
  platform?: { read_only?: boolean, is_demo?: boolean }
}

/**
 * The session's company kind: only an explicit `is_root_company: true` is the root company. The `/me` contract defaults the
 * flag to false, so a missing flag is a branch session — the one reading every customer UI consumer uses.
 */
export function isRootCompanySession(session: { is_root_company?: boolean } | null | undefined): boolean {
  return session?.is_root_company === true
}

/**
 * The session's commercial capabilities: the one derivation every customer UI consumer uses (the BFF repeats it
 * authoritatively). Read-only takes no write capability. A branch session takes none of the writes the root company
 * owns (owner decision 2026-11-29: buying and accepting, automatic renewal, the saved card, restoring and archiving a
 * branch, and deleting the workspace); `branches.manage` stays so a branch can still quote its own branch changes,
 * and every read stays. Only an explicit `is_root_company: true` is the root company: the `/me` contract defaults the
 * flag to false, so a session that never states it is treated as a branch and shows no purchase step.
 * A demo workspace has no subscription, so it takes no commercial capability at all.
 */
export function sessionCustomerCapabilities(session: CustomerSession | null | undefined): CustomerCommercialCapability[] {
  if (session?.platform?.is_demo === true) return []
  const rootCompany = isRootCompanySession(session)
  const readOnly = session?.read_only === true || session?.platform?.read_only === true
  return deriveCustomerCapabilities({ role: session?.role, capabilities: session?.capabilities }).filter(capability => {
    if (READ_CAPABILITIES.has(capability)) return true
    if (readOnly) return false
    return rootCompany || capability === 'branches.manage'
  })
}

/**
 * Whether the session may send this kind of request to the Liwan team: the one rule of the feedback route and of the
 * request button. Feedback and problem reports are every signed-in user's. A trial is asked for by an account that takes
 * writes and a plan change by who may write the subscription; vendor support asks for neither in the customer's name.
 */
export function maySendTeamRequest(kind: RequestTypeCode, session: CustomerSession | null | undefined): boolean {
  if (kind === 'feedback' || kind === 'issue') return true
  if (isVendorSupportSession(session)) return false
  return kind === 'app_trial' ? session?.read_only !== true : sessionCustomerCapabilities(session).includes('subscription.manage')
}

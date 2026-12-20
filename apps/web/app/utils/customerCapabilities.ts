/**
 * Maps a LiwanOS user's real capabilities (liwan.access.service, /api/v1/me) to the
 * customer commercial capability set. One mapping used by the BFF (authoritative)
 * and by the shell navigation (display only).
 *
 *   subscription.manage + branches.manage + billing.read  ← settings.branding.manage OR access.roles.manage
 *       (both are held by the system_admin built-in role; they are the settings-administration capabilities)
 *   subscription.read                                      ← any of the above OR access.users.read
 *       (a settings reader may see plan/usage; no mutations)
 *   tenant.delete                                          ← settings.company.vat.manage
 *       (deleting the whole workspace is the system administrator's alone: that capability is held by the system_admin role only,
 *       never by a custom role or the vendor support role, unlike the capabilities above which a custom role can carry)
 */
export const CUSTOMER_COMMERCIAL_CAPABILITIES = ['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read', 'tenant.delete'] as const
export type CustomerCommercialCapability = (typeof CUSTOMER_COMMERCIAL_CAPABILITIES)[number]

export function deriveCustomerCapabilities(liwanCapabilities: readonly string[] | undefined | null): CustomerCommercialCapability[] {
  const has = (c: string) => Array.isArray(liwanCapabilities) && liwanCapabilities.includes(c)
  const admin = has('settings.branding.manage') || has('access.roles.manage')
  if (admin) {
    const commercial: CustomerCommercialCapability[] = ['subscription.read', 'subscription.manage', 'branches.manage', 'billing.read']
    return has('settings.company.vat.manage') ? [...commercial, 'tenant.delete'] : commercial
  }
  if (has('access.users.read')) return ['subscription.read']
  return []
}

/** The parts of the session the commercial capabilities depend on; a `MeSchema` read fills all three. */
export type CustomerSession = {
  capabilities?: readonly string[] | null
  /** `read_only` on `/me`; the shell's navigation identity keeps the same fact under `platform`. */
  read_only?: boolean
  is_root_company?: boolean
  platform?: { read_only?: boolean }
}

/**
 * The session's company kind: only an explicit `is_root_company: true` is the root company. The `/me` contract defaults the
 * flag to false, so a missing flag is a branch session — the one reading every customer UI consumer uses.
 */
export function isRootCompanySession(session: { is_root_company?: boolean } | null | undefined): boolean {
  return session?.is_root_company === true
}

/**
 * Whether the session may send a change request to the sales team. A read-only account (trial ended, unpaid, cancelled) keeps it:
 * the request is its way back to sales. Only the root company's subscription managers; the relay and the control plane repeat the check.
 */
export function canRequestChange(session: CustomerSession | null | undefined): boolean {
  return isRootCompanySession(session) && deriveCustomerCapabilities(session?.capabilities).includes('subscription.manage')
}

/**
 * The session's commercial capabilities: the one derivation every customer UI consumer uses (the BFF repeats it
 * authoritatively). A read-only seat takes no write capability; a read-only workspace keeps only the root company's `subscription.manage` (it can still pay) and `tenant.delete` (it still sees and withdraws a scheduled deletion). A branch session takes none of the writes the root company
 * owns (owner decision 2026-11-29: accepting an order, automatic renewal, the saved card and deleting the workspace),
 * and every read stays. Only an explicit `is_root_company: true` is the root company: the `/me` contract defaults the
 * flag to false, so a session that never states it is treated as a branch and shows no purchase step.
 */
export function sessionCustomerCapabilities(session: CustomerSession | null | undefined): CustomerCommercialCapability[] {
  const rootCompany = isRootCompanySession(session)
  const seatReadOnly = session?.read_only === true
  const workspaceReadOnly = session?.platform?.read_only === true
  return deriveCustomerCapabilities(session?.capabilities).filter(capability => {
    if (capability === 'subscription.read' || capability === 'billing.read') return true
    if (seatReadOnly) return false
    // A stopped workspace (unpaid, trial over, cancelled) is read-only for its own data, but its root company still pays and asks sales.
    // Its root company also keeps seeing, and withdrawing, a scheduled deletion of the workspace: `tenant.delete` stays, the panel decides what it offers.
    if (workspaceReadOnly) return rootCompany && (capability === 'subscription.manage' || capability === 'tenant.delete')
    return rootCompany || capability === 'branches.manage'
  })
}

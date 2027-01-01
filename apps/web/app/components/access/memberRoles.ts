type RoleName = { ar: string; en: string | null }

/** A role of a company as the role lists answer it. `assignable` is absent from the branch policy's list, whose roles are all delegable. */
export type RoleCandidate = { id: number; name: RoleName; active: boolean; assignable?: boolean; company_id?: number | null }
/** A role someone holds, as their own record names it. */
export type HeldRole = { id: number; name: RoleName; type: string }
/** Why a held role cannot be chosen again: it is disabled, or its application is closed. */
export type HeldRoleWarnings = { disabled: string; closed: string }
export type MemberRoleOption = { id: number; name: RoleName; warning?: string; disabled?: boolean }

/** A role may be newly given to a member of `companyId`: active, assignable, and the company-wide ones or that company's own. */
export function isOfferable(role: RoleCandidate, companyId: number | undefined): boolean {
  return role.active && role.assignable !== false && (role.company_id == null || companyId === undefined || role.company_id === companyId)
}

/** The roles a new member can be given: the one rule both member editors offer. */
export function offerableRoles(roles: RoleCandidate[], companyId: number | undefined): MemberRoleOption[] {
  return roles.filter(role => isOfferable(role, companyId)).map(({ id, name }) => ({ id, name }))
}

/** The roles of ASSIGNMENTS that have a record; a contextual role has none. */
export function heldRoles(assignments: { role: { id: number | null; name: RoleName; type: string } }[]): HeldRole[] {
  return assignments.flatMap(({ role }) => role.id === null ? [] : [{ id: role.id, name: role.name, type: role.type }])
}

/**
 * The roles shown while editing one member: the offerable ones, and every role the member already holds, so none is hidden
 * with no way to clear it. A held role that is no longer offerable carries a warning and can be cleared but not chosen again.
 * The lists leave out only the built-in roles of closed applications, so a built-in role missing from them is one of those.
 */
export function heldRoleOptions(
  roles: RoleCandidate[],
  companyId: number | undefined,
  held: HeldRole[],
  checked: number[],
  warnings: HeldRoleWarnings,
): MemberRoleOption[] {
  const heldIds = new Set(held.map(role => role.id))
  const known = new Set(roles.map(role => role.id))
  const candidates = roles.filter(role => isOfferable(role, companyId) || heldIds.has(role.id))
  return [
    ...candidates.map((role): MemberRoleOption => {
      const offerable = isOfferable(role, companyId)
      return { id: role.id, name: role.name, ...(offerable ? {} : { warning: warnings.disabled, disabled: !checked.includes(role.id) }) }
    }),
    // A held role the list does not carry is still shown from the record that holds it.
    ...held.filter(role => !known.has(role.id)).map((role): MemberRoleOption => ({
      id: role.id, name: role.name, warning: role.type === 'built_in' ? warnings.closed : warnings.disabled, disabled: !checked.includes(role.id),
    })),
  ]
}

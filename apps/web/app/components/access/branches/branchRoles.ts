type BranchRole = { id: number; offered: boolean }

/** The roles the branch pickers show: the offered ones, and one of a closed application only while a saved branch holds it. */
export function branchPickerRoles<Role extends BranchRole>(roles: Role[], savedBranches: { role_ids: number[] }[]): Role[] {
  const held = new Set(savedBranches.flatMap(branch => branch.role_ids))
  return roles.filter(role => role.offered || held.has(role.id))
}

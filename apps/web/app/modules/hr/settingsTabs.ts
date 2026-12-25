import { hasFeature, type TenantIdentity } from '../registry'

/**
 * The locale keys of the HR settings texts that name leave and shifts, for a tenant that lacks one of the two: the
 * page description and the label of the tab holding their cards. `null` with both, so the domain's own texts stand.
 */
export function hrSettingsTextKeys(identity: TenantIdentity): { description: string; timeTab?: string } | null {
  const leave = hasFeature(identity, 'hr.leave')
  const shifts = hasFeature(identity, 'hr.shifts')
  if (leave && shifts) return null
  if (leave) return { description: 'settings.domains.hr.descriptionLeaveOnly', timeTab: 'settings.domains.hr.tabs.leaveOnly' }
  if (shifts) return { description: 'settings.domains.hr.descriptionShiftsOnly', timeTab: 'settings.domains.hr.tabs.shiftsOnly' }
  return { description: 'settings.domains.hr.descriptionWithoutTime' }
}

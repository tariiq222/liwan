import { hasFeature, type TenantIdentity } from '../registry'

/** The label of the settings tab that holds the leave and shifts cards: it names the modules the tenant has. */
export function hrTimeTabLabelKey(identity: TenantIdentity): string {
  if (!hasFeature(identity, 'hr.shifts')) return 'hr.settingsGroups.leaveOnly'
  return hasFeature(identity, 'hr.leave') ? 'hr.settingsGroups.leave' : 'hr.settingsGroups.shiftsOnly'
}

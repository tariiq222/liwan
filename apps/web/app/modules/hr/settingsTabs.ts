import { hasFeature, type TenantIdentity } from '../registry'

const FULL_DESCRIPTION_MODULES = ['hr.leave', 'hr.shifts', 'hr.payroll', 'hr.insurance'] as const
const NEUTRAL_DESCRIPTION_KEY = 'settings.domains.hr.descriptionNeutral'

/**
 * Overrides for the HR settings page header and time tab when the tenant does not have every module the defaults name:
 * the full domain description names leave, shifts, payroll and insurance, so missing any one of the four switches to a
 * single neutral description; the time tab label still narrows to leave-only or shifts-only when just one of those two
 * is open. Returns `null` when all four modules are open so the domain's own texts stand.
 */
export function hrSettingsTextKeys(identity: TenantIdentity): { description: string; timeTab?: string } | null {
  if (FULL_DESCRIPTION_MODULES.every(feature => hasFeature(identity, feature))) return null
  const leave = hasFeature(identity, 'hr.leave')
  const shifts = hasFeature(identity, 'hr.shifts')
  if (leave && !shifts) return { description: NEUTRAL_DESCRIPTION_KEY, timeTab: 'settings.domains.hr.tabs.leaveOnly' }
  if (shifts && !leave) return { description: NEUTRAL_DESCRIPTION_KEY, timeTab: 'settings.domains.hr.tabs.shiftsOnly' }
  return { description: NEUTRAL_DESCRIPTION_KEY }
}

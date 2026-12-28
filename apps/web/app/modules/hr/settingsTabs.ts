import { hasFeature, type TenantIdentity } from '../registry'
import { canReach } from '../../utils/accessPolicy'

const FULL_DESCRIPTION_MODULES = ['hr.leave', 'hr.shifts', 'hr.payroll', 'hr.insurance'] as const
const NEUTRAL_DESCRIPTION_KEY = 'settings.domains.hr.descriptionNeutral'

/** The time tab includes base work week for managers; module-only readers keep their precise module labels. */
export function hrSettingsTextKeys(identity: TenantIdentity): { description: string; timeTab?: string } | null {
  const fullDescription = FULL_DESCRIPTION_MODULES.every(feature => hasFeature(identity, feature))
  const description = fullDescription ? 'settings.domains.hr.description' : NEUTRAL_DESCRIPTION_KEY
  if (canReach(identity, 'hr.employees.manage')) return { description, timeTab: 'hr.workWeek.timeTab' }
  if (fullDescription) return null
  const leave = hasFeature(identity, 'hr.leave')
  const shifts = hasFeature(identity, 'hr.shifts')
  if (leave && !shifts) return { description, timeTab: 'settings.domains.hr.tabs.leaveOnly' }
  if (shifts && !leave) return { description, timeTab: 'settings.domains.hr.tabs.shiftsOnly' }
  return { description }
}

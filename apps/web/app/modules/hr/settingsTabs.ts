import { hasFeature, type TenantIdentity } from '../registry'

const FULL_DESCRIPTION_MODULES = ['hr.shifts', 'hr.payroll', 'hr.insurance'] as const

/** The full description names optional modules; base-only tenants read the neutral description. */
export function hrSettingsTextKeys(identity: TenantIdentity): { description: string } | null {
  return FULL_DESCRIPTION_MODULES.every(feature => hasFeature(identity, feature))
    ? null
    : { description: 'settings.domains.hr.descriptionNeutral' }
}

import { FINANCE_ZATCA_ENVIRONMENT_NAMES, FinanceZatcaModeInputSchema, type FinanceZatcaModeInput, type FinanceZatcaStatus } from '@liwan/contracts'
import { ApiError } from '../../../composables/useApi'

type ZatcaMode = FinanceZatcaStatus['api_mode']

const ORDER: readonly ZatcaMode[] = ['sandbox', 'preprod', 'prod']

/** The environments a company can move to from its current one: only forward, and none once in production. */
export function nextModes(current: ZatcaMode): ZatcaMode[] {
  return ORDER.slice(ORDER.indexOf(current) + 1)
}

/** The exact name the user types to confirm the target environment. */
export function confirmationName(mode: ZatcaMode): string {
  return FINANCE_ZATCA_ENVIRONMENT_NAMES[mode]
}

/** The request for a target, or null while the typed name or (for production) the acknowledgement is not right. */
export function modeRequest(mode: ZatcaMode, confirmation: string, acknowledged: boolean): FinanceZatcaModeInput | null {
  const parsed = FinanceZatcaModeInputSchema.safeParse({ mode, confirmation, ...(mode === 'prod' ? { acknowledge_responsibility: acknowledged } : {}) })
  return parsed.success ? parsed.data : null
}

/** Where a refused switch is fixed: the company profile, or the waiting documents on the page itself. */
const FIX_LINKS: Record<string, { to: string; labelKey: string }> = {
  company_profile_incomplete: { to: '/settings/company', labelKey: 'financeGovernance.zatca.environment.fix.company' },
  zatca_backlog_pending: { to: '/settings/apps/finance?tab=zatca#zatca', labelKey: 'financeGovernance.zatca.environment.fix.backlog' },
}

export function modeErrorLink(cause: unknown): { to: string; labelKey: string } | null {
  return cause instanceof ApiError ? FIX_LINKS[cause.code] ?? null : null
}

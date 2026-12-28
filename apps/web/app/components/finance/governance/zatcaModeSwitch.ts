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

/** The documents a test environment accepted, as the user saw them and whether they acknowledged them. */
export interface TestDocumentsAcknowledgement {
  count: number
  acknowledged: boolean
}

/**
 * The request for a target, or null while the typed name, the acknowledgement of the production responsibility or (when
 * test documents exist) the acknowledgement of those documents is not right. The request echoes the count the user saw.
 */
export function modeRequest(mode: ZatcaMode, confirmation: string, acknowledged: boolean, testDocuments: TestDocumentsAcknowledgement): FinanceZatcaModeInput | null {
  if (testDocuments.count > 0 && !testDocuments.acknowledged) return null
  const parsed = FinanceZatcaModeInputSchema.safeParse({
    mode,
    confirmation,
    ...(mode === 'prod' ? { acknowledge_responsibility: acknowledged } : {}),
    ...(testDocuments.count > 0 ? { acknowledge_test_documents: true, test_documents: testDocuments.count } : {}),
  })
  return parsed.success ? parsed.data : null
}

/** The fresh count of test documents a refused switch reports (the one the user acknowledged was missing or stale), or null for any other failure. */
export function staleTestDocuments(cause: unknown): number | null {
  const count = cause instanceof ApiError && cause.code === 'zatca_test_documents_not_acknowledged' ? cause.details?.test_documents : null
  return typeof count === 'number' ? count : null
}

/** Where a refused switch is fixed: the company profile, or the waiting documents on the page itself. */
const FIX_LINKS: Record<string, { to: string; labelKey: string }> = {
  company_profile_incomplete: { to: '/settings/company', labelKey: 'financeGovernance.zatca.environment.fix.company' },
  zatca_backlog_pending: { to: '/settings/apps/finance?tab=compliance#zatca', labelKey: 'financeGovernance.zatca.environment.fix.backlog' },
}

export function modeErrorLink(cause: unknown): { to: string; labelKey: string } | null {
  return cause instanceof ApiError ? FIX_LINKS[cause.code] ?? null : null
}

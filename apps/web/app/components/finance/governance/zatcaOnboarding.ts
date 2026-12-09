import { FinanceZatcaErrorCodeSchema, FinanceZatcaOnboardInputSchema, type FinanceZatcaStatus } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { financeErrorMessage } from '../financeErrors'

export const OTP_LENGTH = 6

type ZatcaJournal = FinanceZatcaStatus['journals'][number]

/** Whether the onboarding form is offered for a journal: not onboarded yet, or onboarded with a certificate that ended or that ZATCA refused. */
export function isOnboardable(journal: Pick<ZatcaJournal, 'onboarded' | 'renewable'>): boolean {
  return !journal.onboarded || journal.renewable
}

export const ZATCA_JOURNAL_TONE: Record<ZatcaJournal['state'], StatusTone> = {
  not_started: 'neutral',
  compliance_checked: 'info',
  onboarded: 'success',
}

const ERROR_CODES: readonly string[] = FinanceZatcaErrorCodeSchema.options

/** The one-time password as typed: digits only, at most six. */
export function otpDigits(value: string): string {
  return value.replace(/\D/g, '').slice(0, OTP_LENGTH)
}

export function isOtpValid(value: string): boolean {
  return FinanceZatcaOnboardInputSchema.safeParse({ otp: value }).success
}

/** The message to show for a failed onboarding: the user's language for a known code, else the server's own text. */
export function zatcaErrorMessage(cause: unknown, t: (key: string, params?: Record<string, unknown>) => string): string {
  return financeErrorMessage(
    cause,
    code => ERROR_CODES.includes(code) ? `financeGovernance.zatca.errors.${code}` : null,
    t,
    // A certificate that is still valid names the exact moment it ends, in Riyadh time.
    error => typeof error.details?.valid_until === 'string' ? { date: formatDateTime(error.details.valid_until, 'Asia/Riyadh') } : undefined,
  )
}

/** A backlog figure that needs a person's correction turns red when there is one; the others are the cron's work. */
export function backlogTone(id: keyof FinanceZatcaStatus['backlog'], count: number): 'neutral' | 'danger' {
  return (id === 'rejected' || id === 'blocked') && count > 0 ? 'danger' : 'neutral'
}

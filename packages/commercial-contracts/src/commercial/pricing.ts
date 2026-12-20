import { CommercialError } from './types.js'

const isNat = (n: unknown): n is number => typeof n === 'number' && Number.isSafeInteger(n) && n >= 0

function toSafe(v: bigint): number {
  if (v > BigInt(Number.MAX_SAFE_INTEGER)) throw new CommercialError('invalid_quantity')
  return Number(v)
}
/** round-half-up(a / b) for non-negative bigint a and positive b. */
const divHalfUp = (a: bigint, b: bigint): bigint => (2n * a + b) / (2n * b)

export function prorateMinor({ cycleMinor, remainingDays, cycleDays }: { cycleMinor: number; remainingDays: number; cycleDays: number }): number {
  if (!isNat(cycleMinor) || !isNat(remainingDays) || !isNat(cycleDays) || cycleDays < 1 || remainingDays > cycleDays) throw new CommercialError('invalid_billing_period')
  return toSafe(divHalfUp(BigInt(cycleMinor) * BigInt(remainingDays), BigInt(cycleDays)))
}

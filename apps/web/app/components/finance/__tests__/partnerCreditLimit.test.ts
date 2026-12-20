import { describe, expect, it } from 'vitest'
import type { FinancePartnerCreditLimit } from '@liwan/contracts'
import { ApiError } from '../../../composables/useApi'
import {
  buildCreditLimitPatch,
  creditLimitDraftDirty,
  creditLimitDraftFromRecord,
  creditLimitDraftIssue,
  creditLimitIssueKey,
  isCreditLimitConflict,
  partnerCreditLimitFailure,
} from '../partnerCreditLimit'

const record = (overrides: Partial<FinancePartnerCreditLimit> = {}): FinancePartnerCreditLimit => ({
  partner_id: 13,
  currency: 'SAR',
  credit_limit: 7500,
  use_partner_credit_limit: false,
  account_default_credit_limit: 7500,
  open_cheque_amount: 0,
  can_manage: true,
  ...overrides,
})

describe('partner credit limit draft', () => {
  it('starts from the configured state: following the default or a custom amount', () => {
    expect(creditLimitDraftFromRecord(record())).toEqual({ mode: 'default', amount: '7500' })
    const custom = record({ use_partner_credit_limit: true, credit_limit: 12000 })
    expect(creditLimitDraftFromRecord(custom)).toEqual({ mode: 'custom', amount: '12000' })
    // A custom zero (exemption from a positive default) is shown as zero, not as the default.
    expect(creditLimitDraftFromRecord(record({ use_partner_credit_limit: true, credit_limit: 0 }))).toEqual({ mode: 'custom', amount: '0' })
  })

  it('validates a custom amount: non-negative, bounded, and different from the company default', () => {
    const base = record()
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '' }, base)).toBe('required')
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '-1' }, base)).toBe('invalid')
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '1,000' }, base)).toBe('invalid')
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '1e3' }, base)).toBe('invalid')
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '9999999999999.99' }, base)).toBe('tooLarge')
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '7500.00' }, base)).toBe('sameAsDefault')
    expect(creditLimitDraftIssue({ mode: 'custom', amount: '0' }, base)).toBeNull()
    expect(creditLimitDraftIssue({ mode: 'default', amount: 'garbage' }, base)).toBeNull()
    expect(creditLimitIssueKey('sameAsDefault')).toBe('finance.partners.creditLimit.errors.sameAsDefault')
  })

  it('is dirty only when the saved state would change', () => {
    const defaultRecord = record()
    expect(creditLimitDraftDirty({ mode: 'default', amount: '0' }, defaultRecord)).toBe(false)
    expect(creditLimitDraftDirty({ mode: 'default', amount: '7500' }, record({ use_partner_credit_limit: true, credit_limit: 12000 }))).toBe(true)
    expect(creditLimitDraftDirty({ mode: 'custom', amount: '7500' }, defaultRecord)).toBe(true)
    expect(creditLimitDraftDirty({ mode: 'custom', amount: '12000' }, record({ use_partner_credit_limit: true, credit_limit: 12000 }))).toBe(false)
    expect(creditLimitDraftDirty({ mode: 'custom', amount: '12000.00' }, record({ use_partner_credit_limit: true, credit_limit: 12000 }))).toBe(false)
    expect(creditLimitDraftDirty({ mode: 'custom', amount: 'bad' }, record({ use_partner_credit_limit: true, credit_limit: 12000 }))).toBe(true)
  })

  it('builds the strict reset body, override body and zero exemption with both expected values', () => {
    const current = record({ use_partner_credit_limit: true, credit_limit: 12000 })
    expect(buildCreditLimitPatch({ mode: 'default', amount: '7500' }, current)).toEqual({
      expected_credit_limit: 12000,
      expected_default_credit_limit: 7500,
      use_partner_credit_limit: false,
    })
    expect(buildCreditLimitPatch({ mode: 'custom', amount: '9000' }, current)).toEqual({
      expected_credit_limit: 12000,
      expected_default_credit_limit: 7500,
      use_partner_credit_limit: true,
      credit_limit: 9000,
    })
    expect(buildCreditLimitPatch({ mode: 'custom', amount: '0' }, record())).toEqual({
      expected_credit_limit: 7500,
      expected_default_credit_limit: 7500,
      use_partner_credit_limit: true,
      credit_limit: 0,
    })
    expect(buildCreditLimitPatch({ mode: 'custom', amount: '7500' }, record())).toBeNull()
    expect(buildCreditLimitPatch({ mode: 'custom', amount: 'bad' }, record())).toBeNull()
  })

  it('recognises only the stale conflict and maps refusals to local messages', () => {
    expect(isCreditLimitConflict(new ApiError(409, 'conflict', 'stale'))).toBe(true)
    expect(isCreditLimitConflict(new ApiError(409, 'other', 'x'))).toBe(false)
    expect(isCreditLimitConflict(new Error('conflict'))).toBe(false)
    expect(partnerCreditLimitFailure(new ApiError(422, 'invalid', 'server', 'credit_limit'))).toEqual({
      field: 'credit_limit',
      key: 'finance.partners.creditLimit.errors.amountInvalid',
    })
    expect(partnerCreditLimitFailure(new ApiError(403, 'forbidden', 'server'))).toEqual({
      field: null,
      key: 'finance.partners.creditLimit.errors.forbidden',
    })
    expect(partnerCreditLimitFailure(new ApiError(404, 'not_found', 'server'))).toEqual({
      field: null,
      key: 'finance.partners.creditLimit.errors.notFound',
    })
    expect(partnerCreditLimitFailure(new ApiError(409, 'conflict', 'server'))).toEqual({
      field: null,
      key: 'finance.partners.creditLimit.errors.conflict',
    })
    expect(partnerCreditLimitFailure(new ApiError(0, 'http_error', 'offline'))).toEqual({
      field: null,
      key: 'errors.saveUncertain',
    })
    expect(partnerCreditLimitFailure(new Error('boom'))).toEqual({ field: null, key: 'errors.generic' })
  })
})

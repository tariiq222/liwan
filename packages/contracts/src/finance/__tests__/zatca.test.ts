import { describe, expect, it } from 'vitest'
import {
  FinanceZatcaBacklogSchema,
  FinanceZatcaErrorCodeSchema,
  FinanceZatcaModeInputSchema,
  FinanceZatcaModeResultSchema,
  FinanceZatcaOnboardInputSchema,
  FinanceZatcaReadinessSchema,
  FinanceZatcaStatusSchema,
  FinanceZatcaSubmissionSchema,
} from '..'

const SUBMISSION = {
  state: 'rejected',
  mode: 'reporting',
  errors: [{ code: 'BR-KSA-F-06-C01', message: 'The invoice type code is not valid' }],
  warnings: [],
  qr_present: false,
  retry_count: 0,
  last_attempt_at: null,
  next_retry_at: null,
  environment: 'sandbox',
}

const BACKLOG = { to_send: 3, retry: 1, rejected: 2, blocked: 0 }
const STATUS = {
  api_mode: 'sandbox',
  private_key_present: true,
  journals: [{ journal: { id: 7, name: 'Sales' }, onboarded: true, state: 'onboarded', expires_at: '2026-11-30T13:00:00Z', expiry_warning_days: 30, renewable: false }],
  onboarded: true,
  backlog: BACKLOG,
  overdue_reporting: 2,
  test_documents: 4,
  environment_editable: true,
  test_documents_allowed: false,
}

describe('finance ZATCA contracts', () => {
  it('accepts the status with its backlog counts and refuses a missing, negative or stray count', () => {
    expect(FinanceZatcaStatusSchema.parse(STATUS)).toEqual(STATUS)
    expect(FinanceZatcaBacklogSchema.parse(BACKLOG)).toEqual(BACKLOG)
    const { environment_editable: _editable, test_documents_allowed: _allowed, backlog: _backlog, ...withoutBacklog } = STATUS
    expect(() => FinanceZatcaStatusSchema.parse(withoutBacklog)).toThrow()
    expect(() => FinanceZatcaBacklogSchema.parse({ ...BACKLOG, retry: -1 })).toThrow()
    expect(() => FinanceZatcaBacklogSchema.parse({ ...BACKLOG, sent: 1 })).toThrow()
    expect(() => FinanceZatcaBacklogSchema.parse({ to_send: 1, retry: 0, rejected: 0 })).toThrow()
  })

  it('accepts the status in every mode and refuses the retired onboarding flag', () => {
    for (const api_mode of ['sandbox', 'preprod', 'prod'] as const) {
      const status = { ...STATUS, api_mode }
      expect(FinanceZatcaStatusSchema.parse(status)).toEqual(status)
    }
    expect(() => FinanceZatcaStatusSchema.parse({ ...STATUS, onboarding_available: true })).toThrow()
    const { environment_editable: _editable, test_documents_allowed: _allowed, backlog: _backlog, overdue_reporting: _overdue, test_documents: _test, ...readiness } = STATUS
    expect(FinanceZatcaReadinessSchema.parse(readiness)).toEqual(readiness)
  })

  it('carries the renewable flag of an onboarded journal and refuses a status without it', () => {
    const expired = { ...STATUS.journals[0], expires_at: '2026-11-01T13:00:00Z', expiry_warning_days: 0, renewable: true }
    expect(FinanceZatcaStatusSchema.parse({ ...STATUS, journals: [expired] }).journals[0]?.renewable).toBe(true)
    const { renewable: _renewable, ...withoutFlag } = expired
    expect(() => FinanceZatcaStatusSchema.parse({ ...STATUS, journals: [withoutFlag] })).toThrow()
  })

  it('accepts a submission state with ZATCA messages, coded or not', () => {
    expect(FinanceZatcaSubmissionSchema.parse(SUBMISSION)).toEqual(SUBMISSION)
    const retry = { ...SUBMISSION, state: 'retry', errors: [{ code: null, message: 'retry later' }] }
    expect(FinanceZatcaSubmissionSchema.parse(retry)).toEqual(retry)
    for (const state of ['blocked', 'unauthorized']) {
      const local = { ...SUBMISSION, state, errors: [{ code: null, message: 'local' }] }
      expect(FinanceZatcaSubmissionSchema.parse(local)).toEqual(local)
    }
    const none = { state: 'not_applicable', mode: null, errors: [], warnings: [], qr_present: false, retry_count: 0, last_attempt_at: null, next_retry_at: null, environment: null }
    expect(FinanceZatcaSubmissionSchema.parse(none)).toEqual(none)
  })

  it('refuses an unknown state, a stray key and a secret smuggled into the submission', () => {
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...SUBMISSION, state: 'sent' })).toThrow()
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...SUBMISSION, mode: 'prod' })).toThrow()
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...SUBMISSION, csid: 'x' })).toThrow()
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...SUBMISSION, errors: [{ code: null, message: 'x', raw: 1 }] })).toThrow()
  })

  it('carries the retry count and the times of the spaced manual retry', () => {
    const spaced = { ...SUBMISSION, state: 'retry', retry_count: 2, last_attempt_at: '2026-09-11T08:00:00Z', next_retry_at: '2026-09-11T08:05:00Z' }
    expect(FinanceZatcaSubmissionSchema.parse(spaced)).toEqual(spaced)
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...spaced, retry_count: -1 })).toThrow()
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...spaced, next_retry_at: 'soon' })).toThrow()
    const { retry_count: _count, ...without } = spaced
    expect(() => FinanceZatcaSubmissionSchema.parse(without)).toThrow()
    expect(FinanceZatcaErrorCodeSchema.options).toContain('retry_too_soon')
  })

  it('validates the onboarding body: a six-digit OTP and nothing else', () => {
    expect(FinanceZatcaOnboardInputSchema.parse({ otp: '123345' })).toEqual({ otp: '123345' })
    expect(() => FinanceZatcaOnboardInputSchema.parse({ otp: '12345' })).toThrow()
    expect(() => FinanceZatcaOnboardInputSchema.parse({ otp: 123345 })).toThrow()
    expect(() => FinanceZatcaOnboardInputSchema.parse({ otp: '123345', mode: 'prod' })).toThrow()
    expect(() => FinanceZatcaOnboardInputSchema.parse({})).toThrow()
  })

  it('requires the exact environment name and accepts no company or credential inputs', () => {
    expect(FinanceZatcaModeInputSchema.parse({ mode: 'preprod', confirmation: 'SIMULATION' })).toEqual({ mode: 'preprod', confirmation: 'SIMULATION' })
    expect(FinanceZatcaModeInputSchema.safeParse({ mode: 'prod', confirmation: 'SIMULATION' }).success).toBe(false)
    expect(FinanceZatcaModeInputSchema.safeParse({ mode: 'sandbox', confirmation: 'SANDBOX', company_id: 3 }).success).toBe(false)
  })

  it('requires the responsibility acknowledgement for production only', () => {
    const prod = { mode: 'prod', confirmation: 'PRODUCTION' }
    expect(FinanceZatcaModeInputSchema.safeParse(prod).success).toBe(false)
    expect(FinanceZatcaModeInputSchema.safeParse({ ...prod, acknowledge_responsibility: false }).success).toBe(false)
    expect(FinanceZatcaModeInputSchema.parse({ ...prod, acknowledge_responsibility: true })).toEqual({ ...prod, acknowledge_responsibility: true })
    expect(FinanceZatcaModeInputSchema.safeParse({ mode: 'sandbox', confirmation: 'SANDBOX', acknowledge_responsibility: true }).success).toBe(true)
  })

  it('carries the environment of a document and refuses an unknown one or none', () => {
    for (const environment of ['sandbox', 'preprod', 'prod', null]) {
      expect(FinanceZatcaSubmissionSchema.parse({ ...SUBMISSION, environment }).environment).toBe(environment)
    }
    expect(() => FinanceZatcaSubmissionSchema.parse({ ...SUBMISSION, environment: 'simulation' })).toThrow()
    const { environment: _environment, ...without } = SUBMISSION
    expect(() => FinanceZatcaSubmissionSchema.parse(without)).toThrow()
  })

  it('counts the test documents in the status and refuses a missing or negative count', () => {
    expect(FinanceZatcaStatusSchema.parse(STATUS).test_documents).toBe(4)
    const { test_documents: _count, ...without } = STATUS
    expect(() => FinanceZatcaStatusSchema.parse(without)).toThrow()
    expect(() => FinanceZatcaStatusSchema.parse({ ...STATUS, test_documents: -1 })).toThrow()
  })

  it('accepts the test-document acknowledgement with the count the user saw, and nothing looser', () => {
    const base = { mode: 'preprod', confirmation: 'SIMULATION' }
    const input = { ...base, acknowledge_test_documents: true, test_documents: 4 }
    expect(FinanceZatcaModeInputSchema.parse(input)).toEqual(input)
    expect(FinanceZatcaModeInputSchema.parse({ ...base, test_documents: 0 })).toEqual({ ...base, test_documents: 0 })
    expect(FinanceZatcaModeInputSchema.safeParse({ ...input, test_documents: -1 }).success).toBe(false)
    expect(FinanceZatcaModeInputSchema.safeParse({ ...input, test_documents: 1.5 }).success).toBe(false)
    expect(FinanceZatcaModeInputSchema.safeParse({ ...input, acknowledge_test_documents: 'yes' }).success).toBe(false)
  })

  it('answers the mode request with the environment, the change and the test documents', () => {
    const result = { api_mode: 'preprod', changed: true, test_documents: 4 }
    expect(FinanceZatcaModeResultSchema.parse(result)).toEqual(result)
    expect(() => FinanceZatcaModeResultSchema.parse({ api_mode: 'preprod', changed: true })).toThrow()
    expect(() => FinanceZatcaModeResultSchema.parse({ ...result, test_documents: -1 })).toThrow()
  })

  it('names the stable ZATCA error codes', () => {
    expect(FinanceZatcaErrorCodeSchema.options).toContain('zatca_unavailable')
    expect(FinanceZatcaErrorCodeSchema.options).toEqual(expect.arrayContaining(['zatca_backlog_pending', 'zatca_responsibility_not_acknowledged', 'zatca_certificate_still_valid', 'zatca_test_documents_not_acknowledged', 'zatca_test_document', 'zatca_environment_is_set_on_the_root']))
    expect(() => FinanceZatcaErrorCodeSchema.parse('zatca_production_not_released')).toThrow()
    expect(() => FinanceZatcaErrorCodeSchema.parse('zatca_made_up')).toThrow()
  })
})

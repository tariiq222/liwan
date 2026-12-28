import { describe, expect, it } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import { confirmationName, modeErrorLink, modeRequest, nextModes, staleTestDocuments } from '../zatcaModeSwitch'
import { zatcaErrorMessage } from '../zatcaOnboarding'

const NONE = { count: 0, acknowledged: false }

describe('ZATCA environment switch', () => {
  it('moves forward only and nowhere once in production', () => {
    expect(nextModes('sandbox')).toEqual(['preprod', 'prod'])
    expect(nextModes('preprod')).toEqual(['prod'])
    expect(nextModes('prod')).toEqual([])
  })

  it('names each target for the typed confirmation', () => {
    expect(confirmationName('sandbox')).toBe('SANDBOX')
    expect(confirmationName('preprod')).toBe('SIMULATION')
    expect(confirmationName('prod')).toBe('PRODUCTION')
  })

  it('builds the request only when the name is exact and production is acknowledged', () => {
    expect(modeRequest('preprod', 'SIMULATION', false, NONE)).toEqual({ mode: 'preprod', confirmation: 'SIMULATION' })
    expect(modeRequest('preprod', 'simulation', false, NONE)).toBeNull()
    expect(modeRequest('prod', 'PRODUCTION', false, NONE)).toBeNull()
    expect(modeRequest('prod', 'PRODUCTION', true, NONE)).toEqual({ mode: 'prod', confirmation: 'PRODUCTION', acknowledge_responsibility: true })
  })

  it('sends no request until the test documents are acknowledged, and then echoes the count the user saw', () => {
    expect(modeRequest('preprod', 'SIMULATION', false, { count: 4, acknowledged: false })).toBeNull()
    expect(modeRequest('preprod', 'SIMULATION', false, { count: 4, acknowledged: true }))
      .toEqual({ mode: 'preprod', confirmation: 'SIMULATION', acknowledge_test_documents: true, test_documents: 4 })
    expect(modeRequest('prod', 'PRODUCTION', true, { count: 2, acknowledged: true }))
      .toEqual({ mode: 'prod', confirmation: 'PRODUCTION', acknowledge_responsibility: true, acknowledge_test_documents: true, test_documents: 2 })
    expect(modeRequest('prod', 'PRODUCTION', false, { count: 2, acknowledged: true })).toBeNull()
  })

  it('adds nothing about test documents when there are none, even if the box was ticked', () => {
    expect(modeRequest('preprod', 'SIMULATION', false, { count: 0, acknowledged: true })).toEqual({ mode: 'preprod', confirmation: 'SIMULATION' })
  })

  it('reads the fresh count from a refusal that asks for the acknowledgement', () => {
    expect(staleTestDocuments(new ApiError(422, 'zatca_test_documents_not_acknowledged', 'x', 'acknowledge_test_documents', { test_documents: 6 }))).toBe(6)
    expect(staleTestDocuments(new ApiError(422, 'zatca_test_documents_not_acknowledged', 'x'))).toBeNull()
    expect(staleTestDocuments(new ApiError(422, 'zatca_backlog_pending', 'x', undefined, { test_documents: 6 }))).toBeNull()
    expect(staleTestDocuments('boom')).toBeNull()
  })

  it('links a refused switch to where it is fixed', () => {
    expect(modeErrorLink(new ApiError(422, 'company_profile_incomplete', 'x'))?.to).toBe('/settings/company')
    expect(modeErrorLink(new ApiError(422, 'zatca_backlog_pending', 'x'))?.to).toContain('tab=compliance')
    expect(modeErrorLink(new ApiError(422, 'zatca_mode_not_allowed', 'x'))).toBeNull()
    expect(modeErrorLink('boom')).toBeNull()
  })

  it('explains the new codes in the user language', () => {
    const t = (key: string) => key
    expect(zatcaErrorMessage(new ApiError(422, 'zatca_backlog_pending', 'raw'), t)).toBe('financeGovernance.zatca.errors.zatca_backlog_pending')
    expect(zatcaErrorMessage(new ApiError(422, 'zatca_responsibility_not_acknowledged', 'raw'), t)).toBe('financeGovernance.zatca.errors.zatca_responsibility_not_acknowledged')
  })

  it('names the fresh count and its plural form in the test-documents refusal', () => {
    const calls: unknown[][] = []
    const spy = (...args: unknown[]) => { calls.push(args); return 'message' }
    const cause = new ApiError(422, 'zatca_test_documents_not_acknowledged', 'raw', 'acknowledge_test_documents', { test_documents: 5 })
    expect(zatcaErrorMessage(cause, spy)).toBe('message')
    expect(calls).toEqual([['financeGovernance.zatca.errors.zatca_test_documents_not_acknowledged', { count: 5 }, 5]])
  })
})

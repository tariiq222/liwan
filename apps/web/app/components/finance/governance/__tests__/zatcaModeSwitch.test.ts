import { describe, expect, it } from 'vitest'
import { ApiError } from '../../../../composables/useApi'
import { confirmationName, modeErrorLink, modeRequest, nextModes } from '../zatcaModeSwitch'
import { zatcaErrorMessage } from '../zatcaOnboarding'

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
    expect(modeRequest('preprod', 'SIMULATION', false)).toEqual({ mode: 'preprod', confirmation: 'SIMULATION' })
    expect(modeRequest('preprod', 'simulation', false)).toBeNull()
    expect(modeRequest('prod', 'PRODUCTION', false)).toBeNull()
    expect(modeRequest('prod', 'PRODUCTION', true)).toEqual({ mode: 'prod', confirmation: 'PRODUCTION', acknowledge_responsibility: true })
  })

  it('links a refused switch to where it is fixed', () => {
    expect(modeErrorLink(new ApiError(422, 'company_profile_incomplete', 'x'))?.to).toBe('/settings/company')
    expect(modeErrorLink(new ApiError(422, 'zatca_backlog_pending', 'x'))?.to).toContain('tab=zatca')
    expect(modeErrorLink(new ApiError(422, 'zatca_mode_not_allowed', 'x'))).toBeNull()
    expect(modeErrorLink('boom')).toBeNull()
  })

  it('explains the new codes in the user language', () => {
    const t = (key: string) => key
    expect(zatcaErrorMessage(new ApiError(422, 'zatca_backlog_pending', 'raw'), t)).toBe('financeGovernance.zatca.errors.zatca_backlog_pending')
    expect(zatcaErrorMessage(new ApiError(422, 'zatca_responsibility_not_acknowledged', 'raw'), t)).toBe('financeGovernance.zatca.errors.zatca_responsibility_not_acknowledged')
  })
})

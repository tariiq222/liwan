import { describe, expect, it } from 'vitest'
import { personalEmptyStatusKey } from '../personalEmptyStatus'

describe('personalEmptyStatusKey', () => {
  it('names the sentence by entry id first, then by section, then a generic one', () => {
    expect(personalEmptyStatusKey({ id: 'hr-insurance', section: 'leave' })).toBe('account.emptyInsurance')
    expect(personalEmptyStatusKey({ id: 'documents', section: 'documents' })).toBe('account.emptyDocuments')
    expect(personalEmptyStatusKey({ id: 'hr-warnings', section: 'requests' })).toBe('account.emptyWarnings')
    expect(personalEmptyStatusKey({ id: 'x', section: 'pay' })).toBe('account.emptyPay')
    expect(personalEmptyStatusKey({ id: 'x', section: 'requests' })).toBe('account.emptyRequests')
    expect(personalEmptyStatusKey({ id: 'x', section: 'assets' })).toBe('account.emptyAssets')
    expect(personalEmptyStatusKey({ id: 'x', section: 'leave' })).toBe('account.emptyService')
  })
})

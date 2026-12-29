import { describe, expect, it } from 'vitest'
import { isCookielessApiPath, PUBLIC_API_METHODS, publicBodyLimit, MAX_PUBLIC_API_BODY } from '../publicApi'

describe('public buy-link API admission', () => {
  it.each(['preview', 'challenge', 'verify', 'quote', 'order'])('admits %s only as a bounded cookieless POST', action => {
    const path = `/api/v1/public/payments/buy-links/${action}`
    expect(PUBLIC_API_METHODS.get(path)).toEqual(['POST'])
    expect(isCookielessApiPath(path)).toBe(true)
    expect(publicBodyLimit(path)).toBe(MAX_PUBLIC_API_BODY)
  })
})

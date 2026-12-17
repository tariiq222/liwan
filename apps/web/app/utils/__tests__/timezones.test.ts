import { describe, expect, it } from 'vitest'
import { COMMON_TIMEZONES, formatTimezoneLabel, utcOffset } from '../timezones'

const arMessages: Record<string, string> = {
  'settings.maintenance.timezones.riyadh': 'الرياض — السعودية',
  'settings.maintenance.timezones.dubai': 'دبي — الإمارات',
  'settings.maintenance.timezones.utc': 'التوقيت العالمي',
}

const t = (key: string) => arMessages[key] ?? key
const te = (key: string) => key in arMessages

describe('timezones', () => {
  it('lists Riyadh first among the common timezones and includes UTC', () => {
    expect(COMMON_TIMEZONES[0]).toBe('Asia/Riyadh')
    expect(COMMON_TIMEZONES).toContain('UTC')
    expect(COMMON_TIMEZONES.length).toBeGreaterThanOrEqual(15)
  })

  it('formats known timezones with their localized name and Latin UTC offset', () => {
    expect(formatTimezoneLabel('Asia/Riyadh', t, te, 'ar')).toBe('الرياض — السعودية (UTC+3)')
    expect(formatTimezoneLabel('Asia/Dubai', t, te, 'ar')).toBe('دبي — الإمارات (UTC+4)')
    expect(formatTimezoneLabel('UTC', t, te, 'ar')).toBe('التوقيت العالمي (UTC)')
  })

  it('falls back to a readable IANA name with offset for unlisted or untranslated timezones', () => {
    expect(formatTimezoneLabel('Asia/Tokyo', t, te, 'ar')).toBe('Asia / Tokyo (UTC+9)')
    expect(formatTimezoneLabel('America/Los_Angeles', t, te, 'ar')).toMatch(/^America \/ Los Angeles \(UTC[-+]\d+\)$/)
    // When te reports a known key missing, falls back instead of showing the raw key path.
    expect(formatTimezoneLabel('Asia/Kuwait', t, () => false, 'ar')).toBe('Asia / Kuwait (UTC+3)')
  })

  it('handles blank and invalid timezone identifiers gracefully', () => {
    expect(formatTimezoneLabel('', t, te, 'ar')).toBe('')
    expect(formatTimezoneLabel('   ', t, te, 'ar')).toBe('')
    expect(utcOffset('Invalid/Zone')).toBeNull()
    expect(formatTimezoneLabel('Invalid/Zone', t, te, 'ar')).toBe('Invalid / Zone')
  })

  it('supports callers that omit te', () => {
    expect(formatTimezoneLabel('Asia/Riyadh', key => key)).toBe('settings.maintenance.timezones.riyadh (UTC+3)')
  })
})

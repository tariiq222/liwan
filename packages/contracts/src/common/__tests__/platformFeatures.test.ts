import { describe, expect, it } from 'vitest'
import { PlatformFeatureSchema } from '../platformFeatures'

const feature = {
  key: 'test_app.extra', type: 'boolean', owner: 'liwan_platform', parent: 'test_app.enabled', requires: [],
  label_ar: 'الإضافي', label_en: 'Extra', off_warning_ar: 'ستتوقف الرسائل', off_warning_en: 'Messages will stop', presets: [],
}

describe('PlatformFeatureSchema', () => {
  it('parses a module with its switch-off warnings and a feature without them', () => {
    expect(PlatformFeatureSchema.parse(feature)).toEqual(feature)
    expect(PlatformFeatureSchema.safeParse({ ...feature, off_warning_ar: null, off_warning_en: null }).success).toBe(true)
  })

  it('refuses an item missing either warning key', () => {
    const { off_warning_ar: _ar, ...withoutArabic } = feature
    const { off_warning_en: _en, ...withoutEnglish } = feature
    expect(PlatformFeatureSchema.safeParse(withoutArabic).success).toBe(false)
    expect(PlatformFeatureSchema.safeParse(withoutEnglish).success).toBe(false)
  })
})

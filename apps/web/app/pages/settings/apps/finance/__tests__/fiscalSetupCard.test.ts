import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

// The fiscal rules own the messages the card shows. The card's template guards live in PAGE_TEMPLATES in
// tools/ui_policy.py; its behaviour rules live in the composable unit test and the card flow test.
// The test lives under app/pages/settings/apps/finance/__tests__; read from the app root.
const web = resolve(import.meta.dirname, '../../../../../../')
const read = (path: string) => readFileSync(resolve(web, path), 'utf8')

const RULES = 'app/composables/finance/financeFiscalSetup.ts'

describe('the fiscal rules own the messages the card shows', () => {
  it('maps every refusal code the card knows to a locale key that exists in both languages', () => {
    const rules = read(RULES)
    const keys = [...rules.matchAll(/'finance\.setup\.fiscal\.errors\.[a-z_]+'/g)].map(match => match[0].slice(1, -1))
    expect(keys.length).toBeGreaterThan(0)
    for (const locale of ['ar', 'en']) {
      const messages = JSON.parse(read(`i18n/locales/${locale}/finance.json`)) as { finance: { setup: { fiscal: { errors: Record<string, string> } } } }
      for (const key of new Set(keys)) {
        const short = key.replace('finance.setup.fiscal.errors.', '')
        expect(messages.finance.setup.fiscal.errors[short], `${locale}:${short}`).toBeTruthy()
      }
    }
  })

  it('keeps the Arabic and English hard lock keys in step', () => {
    const hardLock = (locale: string) => {
      const messages = JSON.parse(read(`i18n/locales/${locale}/finance.json`)) as { finance: { setup: { hardLock: Record<string, unknown> } } }
      return messages.finance.setup.hardLock
    }
    expect(Object.keys(hardLock('ar')).sort()).toEqual(Object.keys(hardLock('en')).sort())
    for (const code of ['invalidLockDate', 'hardLockEarlier', 'hardLockFuture']) {
      expect((hardLock('ar').errors as Record<string, string>)[code], code).toBeTruthy()
      expect((hardLock('en').errors as Record<string, string>)[code], code).toBeTruthy()
    }
  })

  it('keeps the Arabic and English fiscal keys in step', () => {
    const fiscal = (locale: string) => {
      const messages = JSON.parse(read(`i18n/locales/${locale}/finance.json`)) as { finance: { setup: { fiscal: Record<string, unknown> } } }
      return messages.finance.setup.fiscal
    }
    expect(Object.keys(fiscal('ar')).sort()).toEqual(Object.keys(fiscal('en')).sort())
    const errors = (locale: string) => Object.keys((fiscal(locale).errors ?? {}) as Record<string, string>).sort()
    expect(errors('ar')).toEqual(errors('en'))
    expect(errors('ar')).toContain('request_context_changed')
    expect(errors('ar')).toContain('invalid_request_context')
  })
})

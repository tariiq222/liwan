import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { HOST_REPORTS_NOT_CONFIGURED, NO_HOST_REPORTS, platformCatalogStatusSchema } from '@liwan/commercial-contracts/platform/read'
import { CATALOG_STATUS_TONE, hostState, sellableTierNames, shortCommit } from '../app/components/platform-center/releases/releaseViews'

const locale = (code: string) => JSON.parse(readFileSync(join(__dirname, '..', 'i18n', 'locales', code, 'platformCenterReleases.json'), 'utf8')).platformCenterReleases

describe('host releases', () => {
  it('names an unreadable report before a stale one', () => {
    expect(hostState({ state: 'unreadable', stale: true }).state).toBe('unreadable')
    expect(hostState({ state: 'reported', stale: true })).toMatchObject({ state: 'stale', tone: 'destructive' })
    expect(hostState({ state: 'reported', stale: false })).toMatchObject({ state: 'fresh', tone: 'success' })
  })

  it('shortens a commit', () => {
    expect(shortCommit('0123456789abcdef0123456789abcdef01234567')).toBe('0123456')
  })
})

describe('catalog summary', () => {
  it('lists the applications for sale by name, without the base tier', () => {
    const tiers = [{ id: 'core', name: 'Core', sellable: true }, { id: 'crm', name: 'CRM', sellable: true }, { id: 'hr', name: '', sellable: true }, { id: 'lab', name: 'Lab', sellable: false }]
    expect(sellableTierNames({ solution: { base_modules: [], tiers } })).toEqual(['CRM', 'hr'])
  })

  it('words and tones every status and every empty note in both languages', () => {
    for (const code of ['ar', 'en']) {
      for (const status of platformCatalogStatusSchema.options) {
        expect(CATALOG_STATUS_TONE[status]).toBeTruthy()
        expect(locale(code).catalog.statuses[status], `${code} ${status}`).toEqual(expect.any(String))
      }
      for (const note of [HOST_REPORTS_NOT_CONFIGURED, NO_HOST_REPORTS]) expect(locale(code).hosts.notes[note], `${code} ${note}`).toEqual(expect.any(String))
    }
  })
})

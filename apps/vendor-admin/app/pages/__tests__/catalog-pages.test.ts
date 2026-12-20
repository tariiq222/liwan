import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const root = resolve(import.meta.dirname, '../../..')
const page = (p: string) => readFileSync(resolve(root, `app/pages/${p}`), 'utf8')

describe('/catalog/releases: a version with no step', () => {
  const list = page('catalog/releases/index.vue')
  const record = page('catalog/releases/[id].vue')

  it('offers no publish or validate action on the list or the record', () => {
    for (const src of [list, record]) {
      expect(src).not.toContain('<VendorCatalogVersionAction')
      expect(src).not.toContain('catalog-approve')
      expect(src).not.toContain("t('vendor.catalog.timeline.approve')")
    }
  })

  it('says a legacy draft has to be imported again, on the list and on the record, with no action', () => {
    expect(list).toContain('legacyDraft(version.status)')
    expect(list).toContain("t('vendor.catalog.legacyDraft')")
    expect(record).toContain('legacyDraft(version.status)')
    expect(record).toContain("t('vendor.catalog.legacyDraft')")
  })
})

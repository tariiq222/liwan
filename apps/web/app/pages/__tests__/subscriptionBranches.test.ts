import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const locale = (name: 'ar' | 'en') => JSON.parse(read(`i18n/locales/${name}/subscription.json`)).subscription

// A tenant no longer buys, archives or restores a branch itself: the branches page lists them and asks the sales team.
describe('the subscription branches page', () => {
  const list = read('app/pages/subscription/branches.vue'), row = read('app/components/subscription/BranchSummary.vue')
  it('offers a request on the topic branches to the root company manager, and names who to ask to anyone else', () => {
    expect(list).toContain(`v-if="canRequest" :to="changeRequestTo({ topic: 'branches' })"`)
    expect(list).toContain(`<p v-if="!canRequest"`)
    expect(list).toContain("rootCompany ? 'subscription.request.askManager' : 'subscription.change.rootCompanyRequired'")
  })
  it('has no quote, order, archive or restore step and no purchase route', () => {
    for (const source of [list, row]) expect(source).not.toMatch(/branchQuote|api\.accept|SharedInlineConfirm|archive|restore|PriceBreakdown|branches\/new/)
    expect(row).toContain("summary.items.filter(i => i.kind === 'extra')")
  })
  it('words the request in both languages and keeps no purchase or archive strings', () => {
    for (const name of ['ar', 'en'] as const) {
      const strings = locale(name).branches
      expect(strings.request, name).toBeTruthy()
      for (const gone of ['archive', 'restore', 'refusals', 'newTitle', 'newDescription', 'addName', 'review', 'accept', 'add']) expect(strings[gone], `${name}.${gone}`).toBeUndefined()
    }
  })
})

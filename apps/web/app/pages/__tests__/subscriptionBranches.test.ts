import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { archiveCovered, branchRoom, restoreCovered } from '../../utils/subscription'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const locale = (name: 'ar' | 'en') => JSON.parse(read(`i18n/locales/${name}/subscription.json`)).subscription

// A tenant manages alone the branches its configuration covers, with no price and no payment; anything that would change what it pays is asked of sales.
describe('the room of the covered branches', () => {
  const summary = (free_extra_allowed: number, free_extra_used: number, paid = 0) => ({ free_extra_allowed, free_extra_used, paid })
  it('is what is left of the included branches, and none once a paid branch exists', () => {
    expect(branchRoom(summary(2, 1))).toBe(1)
    expect(branchRoom(summary(2, 2))).toBe(0)
    expect(branchRoom(summary(0, 0))).toBe(0)
    expect(branchRoom(summary(2, 2, 1))).toBe(0)
    expect(branchRoom(summary(2, 1, 1))).toBe(0)
  })
  it('lets an archive through only while nothing is paid, and a restore only with room', () => {
    expect(archiveCovered(summary(2, 2))).toBe(true)
    expect(archiveCovered(summary(2, 2, 1))).toBe(false)
    expect(restoreCovered(summary(2, 1))).toBe(true)
    expect(restoreCovered(summary(2, 2))).toBe(false)
  })
})

describe('the subscription branches pages', () => {
  const list = read('app/pages/subscription/branches.vue'), row = read('app/components/subscription/BranchSummary.vue'), created = read('app/pages/subscription/branches/new.vue')
  it('offers the add while there is room, and the request to sales when there is none', () => {
    expect(list).toContain('v-if="canManage && room > 0" to="/subscription/branches/new"')
    expect(list).toContain('v-else-if="canRequest" :to="requestTo"')
    expect(list).toContain("t('subscription.branches.room'")
    expect(created).toContain('room === 0'); expect(created).toContain('names.length < room')
  })
  it('quotes and places in one step, and shows no price, no breakdown and no payment step', () => {
    for (const source of [list, row, created]) expect(source).not.toMatch(/PriceBreakdown|QUOTE_IS_EXPIRED|payPath|startCardPayment|due_now/)
    expect(list).toContain('api.branchQuote('); expect(list).toContain('api.accept(action')
    expect(created).toContain('api.branchQuote('); expect(created).toContain('api.accept(action')
    expect(list).toContain("path: '/subscription/status'"); expect(created).toContain("path: '/subscription/status'")
  })
  it('sends an archive or a restore that would change the paid number to the request panel', () => {
    expect(row).toContain('v-if="canArchive"'); expect(row).toContain('data-testid="branch-archive-request"')
    expect(row).toContain('v-if="canRestore"'); expect(row).toContain('data-testid="branch-restore-request"')
    expect(row).toContain("changeRequestTo({ topic: 'branches' })")
  })
  it('names the refusal that sends the customer to sales, in both languages', () => {
    expect(list).toContain("'self_change_disabled'"); expect(created).toContain("'self_change_disabled'")
    for (const name of ['ar', 'en'] as const) {
      const strings = locale(name).branches
      for (const key of ['failed', 'branch_name_taken', 'branch_limit_exceeded', 'branch_not_archived', 'self_change_disabled']) expect(strings.refusals[key], `${name}.${key}`).toBeTruthy()
      for (const key of ['open', 'ask', 'title', 'action', 'description']) { expect(strings.archive[key], `${name}.archive.${key}`).toBeTruthy(); expect(strings.restore[key], `${name}.restore.${key}`).toBeTruthy() }
      for (const key of ['room', 'full', 'add', 'create', 'request']) expect(strings[key], `${name}.${key}`).toBeTruthy()
      // The pages the tenant acts on say nothing about prices or payment (only the refusal explains why sales must do it).
      expect(JSON.stringify([strings.room, strings.full, strings.add, strings.create, strings.archive, strings.restore, strings.newTitle, strings.newDescription])).not.toMatch(/price|pay|سعر|دفع/i)
    }
  })
})

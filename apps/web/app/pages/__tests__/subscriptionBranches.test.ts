import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import { branchRefusalKey, branchRoom } from '../../utils/subscription'

const root = resolve(import.meta.dirname, '../../..')
const read = (p: string) => readFileSync(resolve(root, p), 'utf8')
const locale = (name: 'ar' | 'en') => JSON.parse(read(`i18n/locales/${name}/subscription.json`)).subscription

// A tenant manages alone the branches its configuration covers, with no price and no payment; anything that would change what it pays is asked of sales.
describe('the room of the places an agreement gives', () => {
  const summary = (places: number, places_used: number) => ({ places, places_used })
  it('is what is left of the places, never below zero', () => {
    expect(branchRoom(summary(5, 0))).toBe(5)
    expect(branchRoom(summary(5, 4))).toBe(1)
    expect(branchRoom(summary(5, 5))).toBe(0)
    expect(branchRoom(summary(2, 3))).toBe(0)
    expect(branchRoom(summary(0, 0))).toBe(0)
  })
})

describe('the subscription branches pages', () => {
  const list = read('app/pages/subscription/branches.vue'), row = read('app/components/subscription/BranchSummary.vue'), created = read('app/pages/subscription/branches/new.vue')
  it('offers the add while there is room, and the request to sales when there is none', () => {
    expect(list).toContain('v-if="canManage && room > 0" to="/subscription/branches/new"')
    expect(list).toContain('v-else-if="canRequest" :to="requestTo"')
    expect(row).toContain("t('subscription.branches.room'")
    expect(created).toContain('room === 0'); expect(created).toContain('names.length < room')
  })
  it('quotes and places in one step, and shows no price, no breakdown and no payment step', () => {
    for (const source of [list, row, created]) expect(source).not.toMatch(/PriceBreakdown|QUOTE_IS_EXPIRED|payPath|startCardPayment|due_now/)
    expect(list).toContain('api.branchQuote('); expect(list).toContain('api.accept(action')
    expect(created).toContain('api.branchQuote('); expect(created).toContain('api.accept(action')
    expect(list).toContain("path: '/subscription/status'"); expect(created).toContain("path: '/subscription/status'")
  })
  it('archives freely, restores only into a free place, and asks sales for a restore with none', () => {
    expect(row).toContain("v-if=\"actions && b.state === 'active'\" color=\"error\""); expect(row).not.toContain('branch-archive-request')
    expect(row).toContain('v-if="canRestore"'); expect(row).toContain('data-testid="branch-restore-request"')
    expect(row).toContain("changeRequestTo({ topic: 'branches' })")
  })
  it('names the places, never a free or a paid branch', () => {
    expect(row).toContain("t('subscription.branches.room'"); expect(row).not.toMatch(/billing|freeUsed|subscription\.branches\.paid/)
    for (const name of ['ar', 'en'] as const) for (const key of ['billing', 'freeUsed', 'paid']) expect(locale(name).branches[key], `${name}.${key}`).toBeUndefined()
    expect(locale('ar').branches.room).toContain('في اتفاقك')
  })
  it('names the refusal that sends the customer to sales, in both languages', () => {
    // A change still open is waited out, not finished or cancelled by the tenant: it has its own sentence on the list page and the add panel.
    expect(list).toContain("'subscription_change_pending'"); expect(created).toContain('branchRefusalKey(failureCode.value)')
    expect(branchRefusalKey('subscription_change_pending')).toBe('subscription.branches.refusals.subscription_change_pending')
    expect(branchRefusalKey('branch_name_taken')).toBe('subscription.branches.refusals.branch_name_taken')
    expect(branchRefusalKey('anything_else')).toBe('subscription.branches.refusals.failed')
    for (const name of ['ar', 'en'] as const) expect(locale(name).branches.refusals.subscription_change_pending, name).toBeTruthy()
    expect(list).toContain("'self_change_disabled'"); expect(created).toContain("'self_change_disabled'")
    for (const name of ['ar', 'en'] as const) {
      const strings = locale(name).branches
      for (const key of ['failed', 'branch_name_taken', 'branch_limit_exceeded', 'branch_not_archived', 'self_change_disabled']) expect(strings.refusals[key], `${name}.${key}`).toBeTruthy()
      for (const key of ['open', 'title', 'action', 'description']) expect(strings.archive[key], `${name}.archive.${key}`).toBeTruthy()
      for (const key of ['open', 'ask', 'title', 'action', 'description']) expect(strings.restore[key], `${name}.restore.${key}`).toBeTruthy()
      for (const key of ['room', 'full', 'add', 'create', 'request']) expect(strings[key], `${name}.${key}`).toBeTruthy()
      // The pages the tenant acts on say nothing about prices or payment (only the refusal explains why sales must do it).
      expect(JSON.stringify([strings.room, strings.full, strings.add, strings.create, strings.archive, strings.restore, strings.newTitle, strings.newDescription])).not.toMatch(/price|pay|سعر|دفع/i)
    }
  })
})

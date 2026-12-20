import { computed, nextTick, reactive, ref, watch } from 'vue'
import { expect, it, vi } from 'vitest'
import { dealRelease, dealTerms } from '../../__tests__/dealFixtures'
import { draftFromTerms } from '../../utils/vendorAgreements'
import { useDealForm } from '../useDealForm'

for (const [name, value] of Object.entries({ computed, reactive, ref, watch })) vi.stubGlobal(name, value)
vi.stubGlobal('useI18n', () => ({ t: (key: string, params?: Record<string, string>) => (params && Object.keys(params).length ? `${key} ${JSON.stringify(params)}` : key) }))
const form = (over: Partial<Parameters<typeof useDealForm>[0]> = {}) => useDealForm({ initial: draftFromTerms(dealTerms()), release: () => dealRelease, base: () => null, ...over })

it('stands for the terms typed, knows when they changed, and lists errors only after an attempt', () => {
  const f = form()
  expect(f.terms.value).toEqual(dealTerms()); expect(f.dirty.value).toBe(false)
  f.draft.users = ''
  expect(f.dirty.value).toBe(true); expect(f.valid()).toBe(false); expect(f.summary.value).toEqual([])
  f.attempted.value = true
  expect(f.summary.value).toEqual([{ field: 'users', message: 'vendor.agreements.fields.users: vendor.agreements.invalid.users' }])
})

it('shows a refusal at its field until the deal is edited, and in the alert when no field is its own', async () => {
  const f = form()
  f.refuse({ status: 422, data: { code: 'downgrade_below_usage', field: 'users.limit', detail: { used: '9' } } })
  expect(f.errors.value.users).toBe('vendor.agreements.belowUsage {"used":"9"}'); expect(f.alert.value).toBeNull()
  f.draft.users = '10'; await nextTick()
  expect(f.errors.value).toEqual({})
  f.refuse({ status: 409, data: { code: 'agreement_open' } })
  expect(f.alert.value).toBe('vendor.commercialErrors.agreement_open')
})

it('puts a refusal about a field the page does not draw in the alert', () => {
  const taken = { status: 409, data: { code: 'workspace_slug_unavailable' } }
  const existing = form(); existing.refuse(taken)
  expect(existing.alert.value).toBe('vendor.commercialErrors.workspace_slug_unavailable')
  const created = form({ ownFields: ['slug'] }); created.refuse(taken)
  expect(created.alert.value).toBeNull(); expect(created.errors.value.slug).toBe('vendor.commercialErrors.workspace_slug_unavailable')
})

it('keeps a conflict through edits, and what was typed when the newer version is loaded', async () => {
  const f = form()
  f.draft.users = '8'
  f.refuse({ status: 409, data: { code: 'revision_conflict' } })
  f.draft.storage_gb = '30'; await nextTick()
  expect(f.refusal.value?.movedOn).toBe(true)
  const newer = draftFromTerms(dealTerms({ users: 6 }))
  f.rebase(newer, false)
  expect(f.refusal.value).toBeNull(); expect(f.draft.users).toBe('8'); expect(f.dirty.value).toBe(true)
  f.rebase(newer, true)
  expect(f.draft.users).toBe('6'); expect(f.dirty.value).toBe(false)
})

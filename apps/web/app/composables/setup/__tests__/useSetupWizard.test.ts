import * as Vue from 'vue'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { SETUP_STEP_KEYS, SetupProgressSchema, type SetupOutcome } from '@liwan/contracts'

vi.mock('../../useSubscription', () => ({ useSubscriptionApi: () => ({}) }))

import { nextSetupStep, prevSetupStep, setupWizardOwnerKey, useSetupWizard } from '../useSetupWizard'

const makeProgress = (outcomes: Array<SetupOutcome | null> = [], closed_at: string | null = null) => SetupProgressSchema.parse({
  steps: SETUP_STEP_KEYS.map((key, index) => ({ key, outcome: outcomes[index] ?? null, recorded_by: null, recorded_at: null })),
  closed_at,
  complete: outcomes.length === SETUP_STEP_KEYS.length && outcomes.every(v => v !== null),
})

function makeMemoryStorage(): Pick<Storage, 'getItem' | 'setItem'> {
  const map = new Map<string, string>()
  return {
    getItem: key => map.get(key) ?? null,
    setItem: (key, value) => { map.set(key, value) },
  }
}

describe('useSetupWizard', () => {
  const stateBag = new Map<string, Vue.Ref<unknown>>()
  const meRef = Vue.ref<{ id: number; company: { id: number } } | null>({ id: 10, company: { id: 1 } })

  beforeEach(() => {
    stateBag.clear()
    meRef.value = { id: 10, company: { id: 1 } }
    ;(globalThis as Record<string, unknown>).useState = <T>(key: string, init: () => T) => {
      if (!stateBag.has(key)) stateBag.set(key, Vue.ref(init()))
      return stateBag.get(key) as Vue.Ref<T>
    }
    ;(globalThis as Record<string, unknown>).useMe = () => ({ me: meRef })
  })

  afterEach(() => {
    delete (globalThis as Record<string, unknown>).useState
    delete (globalThis as Record<string, unknown>).useMe
  })

  it('derives owner key from company id and user id', () => {
    expect(setupWizardOwnerKey({ id: 10, company: { id: 1 } })).toBe('1:10')
    expect(setupWizardOwnerKey({ id: 10, company: null })).toBeNull()
    expect(setupWizardOwnerKey(null)).toBeNull()
  })

  it('navigates cleanly across welcome -> 7 steps -> complete and back', () => {
    expect(nextSetupStep('apps')).toBe('capacity')
    expect(nextSetupStep('contacts')).toBeNull()
    expect(prevSetupStep('capacity')).toBe('apps')
    expect(prevSetupStep('company')).toBeNull()

    const wizard = useSetupWizard()
    wizard.openWizard({ view: 'step', step: 'company' })
    for (const expected of ['apps', 'capacity', 'access', 'team', 'channels', 'contacts'] as const) {
      wizard.goNext()
      expect(wizard.view.value).toBe('step')
      expect(wizard.activeStep.value).toBe(expected)
    }
    wizard.goNext()
    expect(wizard.view.value).toBe('complete')

    wizard.goToStep('company')
    wizard.goPrev()
    expect(wizard.view.value).toBe('welcome')
  })

  it('chooses the right initial view in openWizard from progress', () => {
    const wizard = useSetupWizard()
    wizard.openWizard({ progress: makeProgress([]) })
    expect(wizard.open.value).toBe(true)
    expect(wizard.view.value).toBe('welcome')

    wizard.openWizard({ progress: makeProgress(['done', 'done', null, null, null, null, null]) })
    expect(wizard.view.value).toBe('step')
    expect(wizard.activeStep.value).toBe('capacity')

    wizard.openWizard({ progress: makeProgress(['done', 'skipped', 'done', 'done', 'done', 'done', 'done']) })
    expect(wizard.view.value).toBe('complete')
  })

  it('resets all draft, trialStarted, and modal state when switching company, switching user, or signing out', async () => {
    const scope = Vue.effectScope()
    const wizard = scope.run(() => useSetupWizard())!

    wizard.openWizard({ step: 'capacity' })
    wizard.toggleBundle('bundle-crm')
    wizard.requestedUsers.value = 12
    wizard.requestedStorageMb.value = 40 * 1024
    wizard.requestedExtraBranches.value = 2
    wizard.billingCadence.value = 'year'
    wizard.trialStarted.value = true

    // Switch company in the same browser tab
    meRef.value = { id: 10, company: { id: 2 } }
    await Vue.nextTick()

    expect(wizard.open.value).toBe(false)
    expect(wizard.view.value).toBe('welcome')
    expect(wizard.activeStep.value).toBe('company')
    expect(wizard.selectedBundleIds.value).toEqual([])
    expect(wizard.requestedUsers.value).toBeNull()
    expect(wizard.requestedStorageMb.value).toBeNull()
    expect(wizard.requestedExtraBranches.value).toBeNull()
    expect(wizard.billingCadence.value).toBe('month')
    expect(wizard.trialStarted.value).toBe(false)

    // Mutate again, then sign out -> sign in as another user
    wizard.openWizard({ step: 'apps' })
    wizard.toggleBundle('bundle-hr')
    wizard.trialStarted.value = true

    meRef.value = null
    await Vue.nextTick()
    expect(wizard.open.value).toBe(false)
    expect(wizard.selectedBundleIds.value).toEqual([])
    expect(wizard.trialStarted.value).toBe(false)

    meRef.value = { id: 99, company: { id: 1 } }
    await Vue.nextTick()
    expect(wizard.open.value).toBe(false)
    expect(wizard.trialStarted.value).toBe(false)
    scope.stop()
  })

  it('auto-opens only on the home landing route "/", dedupes via sessionStorage, and skips deep links or handled progress', () => {
    const wizard = useSetupWizard()
    const store = makeMemoryStorage()
    const fresh = makeProgress([])

    // Deep links and non-home routes never auto-open the welcome modal
    for (const path of ['/projects', '/setup', '/subscription/activate', '/settings/team/roles/new']) {
      expect(wizard.maybeAutoOpen(fresh, 1, 10, path, store)).toBe(false)
    }
    expect(wizard.open.value).toBe(false)

    // Already-handled or closed progress never auto-opens
    expect(wizard.maybeAutoOpen(makeProgress(['done']), 1, 10, '/', store)).toBe(false)
    expect(wizard.maybeAutoOpen(makeProgress([], '2026-12-18T10:00:00Z'), 1, 10, '/', store)).toBe(false)

    // Fresh workspace on '/' opens welcome screen once and records in storage
    expect(wizard.maybeAutoOpen(fresh, 1, 10, '/', store)).toBe(true)
    expect(wizard.open.value).toBe(true)
    expect(wizard.view.value).toBe('welcome')

    // Second call for same company+user does not re-open
    wizard.closeWizard()
    expect(wizard.maybeAutoOpen(fresh, 1, 10, '/', store)).toBe(false)
    expect(wizard.open.value).toBe(false)
  })
})

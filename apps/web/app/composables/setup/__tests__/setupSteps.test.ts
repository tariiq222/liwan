import { describe, expect, it, vi } from 'vitest'
import { SETUP_STEP_KEYS, SetupProgressSchema } from '@liwan/contracts'
import { canUseSetup, firstOpenStep, handledSteps, handledVisibleSteps, isVisibleSetupComplete, setupIsOpen, setupTargetAccess, visibleSetupSteps } from '../setupSteps'

// A kind added to the one map of channel kinds reaches the setup step without another list to edit.
vi.mock('../../inbox/inboxChannelKind', async (importOriginal) => {
  const real = await importOriginal<typeof import('../../inbox/inboxChannelKind')>()
  return { ...real, CHANNEL_KIND_FEATURE: { ...real.CHANNEL_KIND_FEATURE, sms: 'inbox.sms' } }
})

const everything = ['settings.company.manage', 'settings.company.read', 'settings.branding.manage', 'settings.subscription.manage', 'access.users.read', 'access.roles.read', 'inbox.channels.manage', 'customers.read']
const platform = (features: string[]) => ({ readable_features: features, writable_features: features, state: 'active', read_only: false })
const admin = { capabilities: everything, is_root_company: true, platform: platform(['inbox.enabled', 'inbox.whatsapp', 'customers.enabled']) }
const progress = (outcomes: Array<'done' | 'skipped' | null>, closed_at: string | null = null) => SetupProgressSchema.parse({
  steps: SETUP_STEP_KEYS.map((key, index) => ({ key, outcome: outcomes[index] ?? null, recorded_by: null, recorded_at: null })),
  closed_at, complete: false,
})

describe('who may use the setup page', () => {
  it('admits a holder of settings.company.manage and nobody else', () => {
    expect(canUseSetup(admin)).toBe(true)
    expect(canUseSetup({ capabilities: ['settings.company.read', 'access.users.read'] })).toBe(false)
    expect(canUseSetup({ capabilities: [] })).toBe(false)
  })

  it('refuses a branch session even with the capability', () => {
    expect(canUseSetup({ ...admin, is_root_company: false })).toBe(false)
    expect(canUseSetup({ ...admin, is_root_company: true })).toBe(true)
  })

  it('reads a session that never states the flag as a branch, as the contract default does', () => {
    expect(canUseSetup({ ...admin, is_root_company: undefined })).toBe(false)
  })
})

describe('setupTargetAccess', () => {
  it('links each of the seven steps to the page that owns its work', () => {
    expect(SETUP_STEP_KEYS).toEqual(['company', 'apps', 'capacity', 'access', 'team', 'channels', 'contacts'])
    expect(setupTargetAccess(admin, 'company')).toEqual({ kind: 'open', to: '/settings/company' })
    expect(setupTargetAccess(admin, 'apps')).toEqual({ kind: 'open', to: '/apps' })
    expect(setupTargetAccess(admin, 'capacity', { commercialEnabled: true })).toEqual({ kind: 'open', to: '/subscription/change' })
    expect(setupTargetAccess(admin, 'access')).toEqual({ kind: 'open', to: '/settings/team/roles' })
    expect(setupTargetAccess(admin, 'channels')).toEqual({ kind: 'open', to: '/settings/apps/inbox?tab=channels#channels' })
    expect(setupTargetAccess(admin, 'team')).toEqual({ kind: 'open', to: '/settings/team/users' })
    expect(setupTargetAccess(admin, 'contacts')).toEqual({ kind: 'open', to: '/customers' })
  })

  it('gates capacity by commercial mode (R8) and root-company subscription.manage permission', () => {
    // non_saas: never links to /subscription/change even for a billing admin.
    expect(setupTargetAccess(admin, 'capacity', { commercialEnabled: false })).toEqual({ kind: 'feature' })
    // SaaS without subscription.manage (only settings.company.manage + access.users.read -> subscription.read only).
    expect(setupTargetAccess({ ...admin, capabilities: ['settings.company.manage', 'access.users.read'] }, 'capacity', { commercialEnabled: true })).toEqual({ kind: 'permission' })
    // SaaS in a branch company: subscription.manage is stripped on branches.
    expect(setupTargetAccess({ ...admin, is_root_company: false }, 'capacity', { commercialEnabled: true })).toEqual({ kind: 'permission' })
    // Vendor support holds the same capabilities and buys nothing for the customer.
    expect(setupTargetAccess({ ...admin, role: 'vendor' }, 'capacity', { commercialEnabled: true })).toEqual({ kind: 'support' })
    expect(setupTargetAccess({ ...admin, role: 'vendor' }, 'capacity', { commercialEnabled: false })).toEqual({ kind: 'feature' })
  })

  it('opens the apps step for an identity with no capabilities, as the page itself is open to every session', () => {
    expect(setupTargetAccess({ capabilities: [] }, 'apps')).toEqual({ kind: 'open', to: '/apps' })
  })

  it('says the application is not in the plan instead of linking to a closed page', () => {
    const noInbox = { ...admin, platform: platform(['customers.enabled']) }
    expect(setupTargetAccess(noInbox, 'channels')).toEqual({ kind: 'feature' })
    expect(setupTargetAccess(noInbox, 'contacts').kind).toBe('open')
  })

  it('offers to connect a channel only while a channel kind may be written', () => {
    const inbox = (kinds: string[], retained: string[] = []) => ({
      ...admin, platform: { ...platform(['inbox.enabled', ...kinds]), readable_features: ['inbox.enabled', ...kinds, ...retained] },
    })
    expect(setupTargetAccess(inbox(['inbox.tiktok']), 'channels').kind).toBe('open')
    expect(setupTargetAccess(inbox(['inbox.sms']), 'channels').kind).toBe('open')
    // A read-only tenant keeps its modules: the step is closed to it, not missing from its plan.
    const readOnly = { ...admin, platform: { ...platform([]), readable_features: ['inbox.enabled', 'inbox.whatsapp'], state: 'suspended', read_only: true } }
    expect(setupTargetAccess(readOnly, 'channels')).toEqual({ kind: 'permission' })
    expect(setupTargetAccess(inbox([]), 'channels')).toEqual({ kind: 'feature' })
    expect(setupTargetAccess(inbox([], ['inbox.whatsapp', 'inbox.tiktok']), 'channels')).toEqual({ kind: 'feature' })
  })

  it('says a missing permission when the application is there but the user lacks the capability', () => {
    expect(setupTargetAccess({ ...admin, capabilities: ['settings.company.manage'] }, 'contacts')).toEqual({ kind: 'permission' })
  })
})

describe('progress helpers', () => {
  it('counts skipped steps as handled', () => {
    expect(handledSteps(progress(['done', 'skipped', null, 'done', null, 'skipped', null]))).toBe(4)
    expect(handledSteps(progress([]))).toBe(0)
  })

  it('finds the first open step or null when all steps are handled', () => {
    expect(firstOpenStep(progress(['done', 'skipped', null, null, null, null, null]))).toBe('capacity')
    expect(firstOpenStep(progress(['done', 'done', 'done', 'done', 'done', 'done', 'done']))).toBeNull()
    expect(firstOpenStep(undefined)).toBeNull()
  })

  it('is open only while the wizard has no closed marker', () => {
    expect(setupIsOpen(progress([]))).toBe(true)
    expect(setupIsOpen(progress([], '2026-11-13T10:00:00'))).toBe(false)
    expect(setupIsOpen(undefined)).toBe(false)
  })

  it('filters out-of-plan steps and computes visible progress and completion', () => {
    const crmOnly = { ...admin, platform: platform(['crm.enabled']) }
    const p = progress(['done', 'done', 'done', 'done', 'done', null, null])
    expect(visibleSetupSteps(crmOnly, p).map(s => s.key)).toEqual(['company', 'apps', 'capacity', 'access', 'team'])
    expect(handledVisibleSteps(crmOnly, p)).toBe(5)
    expect(isVisibleSetupComplete(crmOnly, p)).toBe(true)

    const partial = progress(['done', null, 'skipped', null, null, 'done', 'done'])
    expect(handledVisibleSteps(crmOnly, partial)).toBe(2)
    expect(isVisibleSetupComplete(crmOnly, partial)).toBe(false)

    // non_saas hides capacity as well (Rule R8).
    const nonSaasDone = progress(['done', 'done', null, 'done', 'done', null, null])
    expect(visibleSetupSteps(crmOnly, nonSaasDone, { commercialEnabled: false }).map(s => s.key)).toEqual(['company', 'apps', 'access', 'team'])
    expect(handledVisibleSteps(crmOnly, nonSaasDone, { commercialEnabled: false })).toBe(4)
    expect(isVisibleSetupComplete(crmOnly, nonSaasDone, { commercialEnabled: false })).toBe(true)
  })
})

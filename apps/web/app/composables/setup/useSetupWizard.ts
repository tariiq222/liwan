import { computed, watch, type ComputedRef } from 'vue'
import { useQuery } from '@tanstack/vue-query'
import { SETUP_STEP_KEYS, type SetupProgress, type SetupStepKey } from '@liwan/contracts'
import { firstOpenStep, handledSteps, setupIsOpen } from './setupSteps'
import { sessionCustomerCapabilities } from '../../utils/customerCapabilities'
import { useSubscriptionApi } from '../useSubscription'

export type SetupWizardView = 'welcome' | 'step' | 'complete'

export interface SetupCatalogMoney {
  currency: string
  exponent: number
  minor: number
}

export interface SetupCatalogCadence {
  unit: 'month' | 'year'
  count: number
}

export interface SetupCatalogPrice {
  cadence: SetupCatalogCadence
  amount: SetupCatalogMoney
}

export interface SetupCatalogPlan {
  id: string
  name: string
  trial_days?: number
  included_users?: number
  included_storage_mb?: number
  storage_step_mb?: number
  storage_step_threshold_mb?: number
  storage_large_step_mb?: number
  included_extra_branches?: number
  included_bundle_revision_ids?: readonly string[]
  optional_bundle_revision_ids?: readonly string[]
  prices?: readonly SetupCatalogPrice[]
  user_prices?: readonly SetupCatalogPrice[]
  storage_prices?: readonly SetupCatalogPrice[]
  extra_branch_prices?: readonly SetupCatalogPrice[]
}

export interface SetupCatalogBundle {
  id: string
  name: string
  description?: string
  status?: string
  available?: boolean
  prices?: readonly SetupCatalogPrice[]
}

export interface SetupCatalogPayload {
  plans: readonly SetupCatalogPlan[]
  bundles: readonly SetupCatalogBundle[]
  release?: Record<string, unknown> | null
}

export interface SetupSubscriptionSummary {
  id?: string
  revision?: number
  state?: string | null
  trial_ends_at?: string | null
  applied?: {
    plan_revision_id?: string | null
    bundle_revision_ids?: readonly string[] | null
    cadence?: SetupCatalogCadence | null
    extra_branch_count?: number
    entitlement?: { features?: Record<string, unknown> }
  } | null
}

export interface SetupWizardState {
  ownerKey: string | null
  open: boolean
  view: SetupWizardView
  activeStep: SetupStepKey
  selectedBundleIds: string[]
  requestedUsers: number | null
  requestedStorageMb: number | null
  requestedExtraBranches: number | null
  billingCadence: 'month' | 'year'
  trialStarted: boolean
  autoOpenedKey: string | null
}

const SETUP_CATALOG_STALE_MS = 5 * 60_000
const AUTO_OPEN_EXCLUDED_PREFIXES = ['/setup', '/subscription/activate']

function isMissingStatus(cause: unknown): boolean {
  const err = cause as { statusCode?: number; status?: number; response?: { status?: number } } | null | undefined
  return (err?.statusCode ?? err?.status ?? err?.response?.status) === 404
}

/** Session ownership key (`companyId:userId`) so switching company or signing out/in never leaks wizard state. */
export function setupWizardOwnerKey(
  me: { id?: number | null; company?: { id?: number | null } | null } | null | undefined,
): string | null {
  const companyId = me?.company?.id
  const userId = me?.id
  return companyId && userId ? `${companyId}:${userId}` : null
}

export function freshSetupWizardState(ownerKey: string | null): SetupWizardState {
  return {
    ownerKey,
    open: false,
    view: 'welcome',
    activeStep: SETUP_STEP_KEYS[0],
    selectedBundleIds: [],
    requestedUsers: null,
    requestedStorageMb: null,
    requestedExtraBranches: null,
    billingCadence: 'month',
    trialStarted: false,
    autoOpenedKey: null,
  }
}

/** Whether commercial SaaS UI is active for this runtime and tenant session (Rule R8). */
export function isSetupSaas(commercialMode: string | null | undefined): boolean {
  try {
    const flag = typeof useRuntimeConfig === 'function'
      ? (useRuntimeConfig() as { public?: { customerCommercialEnabled?: unknown } }).public?.customerCommercialEnabled
      : false
    return (flag === true || flag === 'true') && commercialMode !== 'non_saas'
  } catch {
    return false
  }
}

/** Finds a live catalog price entry matching `unit` (`'month' | 'year'`) with `count === 1`. */
export function findCadencePrice(
  prices: readonly SetupCatalogPrice[] | undefined,
  unit: 'month' | 'year',
): SetupCatalogPrice | null {
  if (!prices?.length) return null
  return prices.find(row => row.cadence.unit === unit && row.cadence.count === 1) ?? null
}

export function nextSetupStep(step: SetupStepKey): SetupStepKey | null {
  const index = SETUP_STEP_KEYS.indexOf(step)
  return index >= 0 && index + 1 < SETUP_STEP_KEYS.length ? SETUP_STEP_KEYS[index + 1]! : null
}

export function prevSetupStep(step: SetupStepKey): SetupStepKey | null {
  const index = SETUP_STEP_KEYS.indexOf(step)
  return index > 0 ? SETUP_STEP_KEYS[index - 1]! : null
}

function autoOpenStorageKey(companyId: number, userId: number): string {
  return `liwan:setup-welcome-shown:${companyId}:${userId}`
}

/**
 * Shared live catalog + subscription query for the Apps (Step 2) and Capacity (Step 3) steps.
 * Runs ONLY in `saas` with commercial enabled, after hydration, and when the caller holds `subscription.read`.
 * Makes ZERO requests in `non_saas` or for users without commercial read capability (R8).
 */
export function useSetupCatalog(): {
  isSaas: ComputedRef<boolean>
  canRead: ComputedRef<boolean>
  canManage: ComputedRef<boolean>
  catalog: ComputedRef<SetupCatalogPayload | null>
  subscription: ComputedRef<SetupSubscriptionSummary | null>
  plan: ComputedRef<SetupCatalogPlan | null>
  hasAppliedSubscription: ComputedRef<boolean>
  trialDays: ComputedRef<number>
  loading: ComputedRef<boolean>
  failed: ComputedRef<boolean>
  refetch: () => Promise<unknown>
} {
  const { me } = useMe()
  const hydrated = useHydrated()
  const api = useSubscriptionApi()

  const isSaas = computed(() => me.value !== null && isSetupSaas(me.value.commercial?.mode))
  const capabilities = computed(() => sessionCustomerCapabilities(me.value))
  const canCommercial = (cap: string) => (capabilities.value as readonly string[]).includes(cap)
  const canRead = computed(() => isSaas.value && canCommercial('subscription.read'))
  const canManage = computed(() => isSaas.value && canCommercial('subscription.manage'))

  const query = useQuery({
    queryKey: computed(() => ['setup', 'commercial-catalog', me.value?.company.id ?? null, me.value?.id ?? null]),
    queryFn: async () => {
      const [catalog, subscription] = await Promise.all([
        api.catalog(),
        api.subscription().catch(cause => (isMissingStatus(cause) ? null : Promise.reject(cause))),
      ])
      return {
        catalog: catalog as unknown as SetupCatalogPayload,
        subscription: subscription as unknown as SetupSubscriptionSummary | null,
      }
    },
    enabled: computed(() => hydrated.value && canRead.value),
    staleTime: SETUP_CATALOG_STALE_MS,
    retry: false,
  })

  const catalog = computed(() => (hydrated.value && canRead.value ? (query.data.value?.catalog ?? null) : null))
  const subscription = computed(() => (hydrated.value && canRead.value ? (query.data.value?.subscription ?? null) : null))
  const plan = computed(() => {
    const plans = catalog.value?.plans ?? []
    if (!plans.length) return null
    const appliedPlanId = subscription.value?.applied?.plan_revision_id
    return (appliedPlanId ? plans.find(p => p.id === appliedPlanId) : undefined) ?? plans[0] ?? null
  })
  const hasAppliedSubscription = computed(() => Boolean(subscription.value?.applied))
  const trialDays = computed(() => Number(plan.value?.trial_days ?? 0))
  const loading = computed(() => hydrated.value && canRead.value && query.isPending.value)
  const failed = computed(() => hydrated.value && canRead.value && query.isError.value)
  const refetch = () => (hydrated.value && canRead.value ? query.refetch() : Promise.resolve())

  return {
    isSaas,
    canRead,
    canManage,
    catalog,
    subscription,
    plan,
    hasAppliedSubscription,
    trialDays,
    loading,
    failed,
    refetch,
  }
}

/**
 * Shared state for the first-entry welcome screen and 7-step setup wizard modal.
 * Scoped by `ownerKey` (`companyId:userId`) so switching company or signing out/in resets all draft and modal state.
 */
export function useSetupWizard() {
  const meRef = typeof useMe === 'function' ? useMe().me : null
  const currentOwner = computed(() => setupWizardOwnerKey(meRef?.value))
  const state = useState<SetupWizardState>('liwan-setup-wizard', () => freshSetupWizardState(currentOwner.value))

  function syncOwner(ownerKey: string | null) {
    if (state.value.ownerKey !== ownerKey) {
      state.value = freshSetupWizardState(ownerKey)
    }
  }

  if (meRef) {
    watch(currentOwner, (next) => syncOwner(next), { immediate: true })
  }

  const open = computed({
    get: () => state.value.open,
    set: (value: boolean) => { state.value = { ...state.value, open: value } },
  })
  const view = computed({
    get: () => state.value.view,
    set: (value: SetupWizardView) => { state.value = { ...state.value, view: value } },
  })
  const activeStep = computed({
    get: () => state.value.activeStep,
    set: (value: SetupStepKey) => { state.value = { ...state.value, activeStep: value } },
  })
  const selectedBundleIds = computed({
    get: () => state.value.selectedBundleIds,
    set: (value: string[]) => { state.value = { ...state.value, selectedBundleIds: value } },
  })
  const requestedUsers = computed({
    get: () => state.value.requestedUsers,
    set: (value: number | null) => { state.value = { ...state.value, requestedUsers: value } },
  })
  const requestedStorageMb = computed({
    get: () => state.value.requestedStorageMb,
    set: (value: number | null) => { state.value = { ...state.value, requestedStorageMb: value } },
  })
  const requestedExtraBranches = computed({
    get: () => state.value.requestedExtraBranches,
    set: (value: number | null) => { state.value = { ...state.value, requestedExtraBranches: value } },
  })
  const billingCadence = computed({
    get: () => state.value.billingCadence,
    set: (value: 'month' | 'year') => { state.value = { ...state.value, billingCadence: value } },
  })
  const trialStarted = computed({
    get: () => state.value.trialStarted,
    set: (value: boolean) => { state.value = { ...state.value, trialStarted: value } },
  })

  function openWizard(options?: { step?: SetupStepKey; view?: SetupWizardView; progress?: SetupProgress }) {
    if (options?.view) {
      state.value = {
        ...state.value,
        open: true,
        view: options.view,
        ...(options.step ? { activeStep: options.step } : {}),
      }
      return
    }
    if (options?.step) {
      state.value = { ...state.value, open: true, view: 'step', activeStep: options.step }
      return
    }
    const progress = options?.progress
    if (progress?.complete) {
      state.value = { ...state.value, open: true, view: 'complete' }
      return
    }
    if (progress && handledSteps(progress) === 0) {
      state.value = { ...state.value, open: true, view: 'welcome', activeStep: SETUP_STEP_KEYS[0] }
      return
    }
    const next = firstOpenStep(progress) ?? SETUP_STEP_KEYS[0]
    state.value = { ...state.value, open: true, view: 'step', activeStep: next }
  }

  function closeWizard() {
    state.value = { ...state.value, open: false }
  }

  function startWizard(progress?: SetupProgress) {
    const next = firstOpenStep(progress) ?? SETUP_STEP_KEYS[0]
    state.value = { ...state.value, open: true, view: 'step', activeStep: next }
  }

  function goToStep(step: SetupStepKey) {
    state.value = { ...state.value, view: 'step', activeStep: step }
  }

  function goNext() {
    const next = nextSetupStep(state.value.activeStep)
    if (next) state.value = { ...state.value, view: 'step', activeStep: next }
    else state.value = { ...state.value, view: 'complete' }
  }

  function goPrev() {
    const prev = prevSetupStep(state.value.activeStep)
    if (prev) state.value = { ...state.value, view: 'step', activeStep: prev }
    else state.value = { ...state.value, view: 'welcome' }
  }

  function toggleBundle(bundleId: string) {
    const current = state.value.selectedBundleIds
    const next = current.includes(bundleId) ? current.filter(id => id !== bundleId) : [...current, bundleId]
    state.value = { ...state.value, selectedBundleIds: next }
  }

  function maybeAutoOpen(
    progress: SetupProgress | undefined,
    companyId: number | undefined,
    userId: number | undefined,
    currentPath: string,
    storage?: Pick<Storage, 'getItem' | 'setItem'> | null,
  ): boolean {
    const isBrowser = storage !== undefined || (typeof window !== 'undefined' && typeof window.sessionStorage !== 'undefined')
    if (!isBrowser || !companyId || !userId) return false
    if (!setupIsOpen(progress) || handledSteps(progress) > 0) return false
    if (AUTO_OPEN_EXCLUDED_PREFIXES.some(prefix => currentPath === prefix || currentPath.startsWith(`${prefix}/`))) return false
    const storageKey = autoOpenStorageKey(companyId, userId)
    if (state.value.autoOpenedKey === storageKey) return false
    const store = storage === undefined ? window.sessionStorage : storage
    try {
      if (store?.getItem(storageKey) === '1') return false
      store?.setItem(storageKey, '1')
    } catch {
      return false
    }
    state.value = { ...state.value, autoOpenedKey: storageKey }
    openWizard({ view: 'welcome', progress })
    return true
  }

  return {
    open,
    view,
    activeStep,
    selectedBundleIds,
    requestedUsers,
    requestedStorageMb,
    requestedExtraBranches,
    billingCadence,
    trialStarted,
    syncOwner,
    openWizard,
    closeWizard,
    startWizard,
    goToStep,
    goNext,
    goPrev,
    toggleBundle,
    maybeAutoOpen,
  }
}

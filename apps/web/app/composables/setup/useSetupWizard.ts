import { computed, watch } from 'vue'
import { SETUP_STEP_KEYS, type SetupProgress, type SetupStepKey } from '@liwan/contracts'
import { firstOpenStep, handledSteps, setupIsOpen } from './setupSteps'

export type SetupWizardView = 'welcome' | 'step' | 'complete'

export interface SetupWizardState {
  ownerKey: string | null
  open: boolean
  view: SetupWizardView
  activeStep: SetupStepKey
  autoOpenedKey: string | null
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
    if (currentPath !== '/') return false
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
    syncOwner,
    openWizard,
    closeWizard,
    startWizard,
    goToStep,
    goNext,
    goPrev,
    maybeAutoOpen,
  }
}

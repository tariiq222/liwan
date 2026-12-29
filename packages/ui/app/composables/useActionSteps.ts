import { computed, ref, toValue, watch, type MaybeRefOrGetter, type Ref } from 'vue'

export type ActionStepStatus = 'pending' | 'current' | 'complete' | 'error' | 'skipped'

export interface ActionStep {
  id: string
  title: string
  description?: string
  icon?: string
  optional?: boolean
  status?: ActionStepStatus
  testId?: string
  validate?: () => boolean | Promise<boolean>
}

export interface UseActionStepsOptions {
  initialStep?: string
  linear?: MaybeRefOrGetter<boolean>
}

function addToSet(target: Ref<Set<string>>, id: string) {
  if (target.value.has(id)) return
  const next = new Set(target.value)
  next.add(id)
  target.value = next
}

function deleteFromSet(target: Ref<Set<string>>, id: string) {
  if (!target.value.has(id)) return
  const next = new Set(target.value)
  next.delete(id)
  target.value = next
}

function pruneSet(target: Ref<Set<string>>, validIds: ReadonlySet<string>) {
  let changed = false
  for (const id of target.value) {
    if (!validIds.has(id)) {
      changed = true
      break
    }
  }
  if (!changed) return
  const next = new Set<string>()
  for (const id of target.value) {
    if (validIds.has(id)) next.add(id)
  }
  target.value = next
}

/**
 * Step state machine for multi-step action modals: linear or free navigation,
 * optional skipping, async per-step validation with re-entrancy guard,
 * server-error step jumping, and automatic clamping when conditional steps change.
 */
export function useActionSteps(
  stepsSource: MaybeRefOrGetter<readonly ActionStep[]>,
  options: UseActionStepsOptions = {},
) {
  const steps = computed<readonly ActionStep[]>(() => toValue(stepsSource))
  const isLinear = computed(() => toValue(options.linear) ?? true)

  function resolveInitialId(preferred?: string): string {
    const list = steps.value
    if (preferred && list.some(step => step.id === preferred)) return preferred
    return list[0]?.id ?? ''
  }

  const activeStep = ref<string>(resolveInitialId(options.initialStep))
  const initialIndex = Math.max(0, steps.value.findIndex(step => step.id === activeStep.value))
  const reached = ref<number>(initialIndex)

  const activeIndex = computed<number>(() => {
    const list = steps.value
    if (list.length === 0) return -1
    const index = list.findIndex(step => step.id === activeStep.value)
    return index >= 0 ? index : 0
  })

  const currentStep = computed<ActionStep | null>(() => (
    activeIndex.value >= 0 ? steps.value[activeIndex.value] ?? null : null
  ))

  const isFirst = computed<boolean>(() => activeIndex.value <= 0)
  const isLast = computed<boolean>(() => steps.value.length === 0 || activeIndex.value >= steps.value.length - 1)

  const validating = ref<boolean>(false)
  const errorSteps = ref<Set<string>>(new Set())
  const skippedSteps = ref<Set<string>>(new Set())
  const completedSteps = ref<Set<string>>(new Set())

  const progressPercent = computed<number>(() => {
    const total = steps.value.length
    if (total === 0 || activeIndex.value < 0) return 0
    return Math.min(100, Math.max(0, Math.round(((activeIndex.value + 1) / total) * 100)))
  })

  function markError(id: string) {
    addToSet(errorSteps, id)
  }

  function clearError(id?: string) {
    if (id === undefined) {
      if (errorSteps.value.size > 0) errorSteps.value = new Set()
      return
    }
    deleteFromSet(errorSteps, id)
  }

  function stepStatus(step: ActionStep, index: number): ActionStepStatus {
    if (step.status) return step.status
    if (errorSteps.value.has(step.id)) return 'error'
    if (step.id === activeStep.value) return 'current'
    if (
      completedSteps.value.has(step.id)
      || (isLinear.value && !skippedSteps.value.has(step.id) && activeIndex.value >= 0 && index < activeIndex.value)
    ) return 'complete'
    return 'pending'
  }

  function canSelect(id: string): boolean {
    const targetIndex = steps.value.findIndex(step => step.id === id)
    if (targetIndex < 0) return false
    if (!isLinear.value) return true
    return targetIndex <= reached.value
  }

  async function next(): Promise<boolean> {
    if (validating.value) return false
    const step = currentStep.value
    if (!step) return false

    if (step.validate) {
      validating.value = true
      let ok = false
      try {
        ok = await step.validate()
      } catch (error) {
        markError(step.id)
        throw error
      } finally {
        validating.value = false
      }
      if (!ok) {
        markError(step.id)
        return false
      }
    }

    clearError(step.id)
    addToSet(completedSteps, step.id)
    deleteFromSet(skippedSteps, step.id)

    if (!isLast.value) {
      const nextIndex = activeIndex.value + 1
      const target = steps.value[nextIndex]
      if (target) {
        activeStep.value = target.id
        reached.value = Math.max(reached.value, nextIndex)
      }
    }
    return true
  }

  function prev(): boolean {
    if (isFirst.value || validating.value) return false
    const target = steps.value[activeIndex.value - 1]
    if (!target) return false
    activeStep.value = target.id
    return true
  }

  function skip(): boolean {
    if (validating.value) return false
    const step = currentStep.value
    if (!step || !step.optional || isLast.value) return false
    clearError(step.id)
    deleteFromSet(completedSteps, step.id)
    addToSet(skippedSteps, step.id)

    const nextIndex = activeIndex.value + 1
    const target = steps.value[nextIndex]
    if (!target) return false
    activeStep.value = target.id
    reached.value = Math.max(reached.value, nextIndex)
    return true
  }

  function goTo(id: string, opts: { force?: boolean } = {}): boolean {
    if (validating.value && !opts.force) return false
    const targetIndex = steps.value.findIndex(step => step.id === id)
    if (targetIndex < 0) return false
    if (!opts.force && !canSelect(id)) return false
    activeStep.value = id
    reached.value = Math.max(reached.value, targetIndex)
    return true
  }

  function jumpToStep(id: string, opts: { markAsError?: boolean } = {}): boolean {
    const moved = goTo(id, { force: true })
    if (moved && opts.markAsError) markError(id)
    return moved
  }

  function reset(stepId?: string) {
    const targetId = resolveInitialId(stepId ?? options.initialStep)
    activeStep.value = targetId
    const idx = steps.value.findIndex(step => step.id === targetId)
    reached.value = Math.max(0, idx)
    validating.value = false
    errorSteps.value = new Set()
    skippedSteps.value = new Set()
    completedSteps.value = new Set()
  }

  watch(steps, (nextSteps, prevSteps) => {
    const validIds = new Set(nextSteps.map(step => step.id))
    pruneSet(errorSteps, validIds)
    pruneSet(skippedSteps, validIds)
    pruneSet(completedSteps, validIds)

    if (nextSteps.length === 0) {
      activeStep.value = ''
      reached.value = 0
      return
    }

    const existingIndex = nextSteps.findIndex(step => step.id === activeStep.value)
    if (existingIndex >= 0) {
      const maxIndex = nextSteps.length - 1
      reached.value = Math.max(existingIndex, Math.min(reached.value, maxIndex))
      return
    }

    const prevIndex = prevSteps ? prevSteps.findIndex(step => step.id === activeStep.value) : -1
    const fallbackIndex = activeStep.value === ''
      ? Math.max(0, nextSteps.findIndex(step => step.id === resolveInitialId(options.initialStep)))
      : Math.min(Math.max(0, prevIndex >= 0 ? prevIndex : reached.value), nextSteps.length - 1)
    activeStep.value = nextSteps[fallbackIndex]!.id
    reached.value = Math.max(fallbackIndex, Math.min(reached.value, nextSteps.length - 1))
  }, { flush: 'sync' })

  return {
    steps,
    activeStep,
    activeIndex,
    currentStep,
    reached,
    isFirst,
    isLast,
    validating,
    errorSteps,
    skippedSteps,
    completedSteps,
    progressPercent,
    stepStatus,
    canSelect,
    next,
    prev,
    skip,
    goTo,
    markError,
    clearError,
    jumpToStep,
    reset,
  }
}

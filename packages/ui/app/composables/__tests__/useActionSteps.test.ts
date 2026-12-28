import { ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useActionSteps, type ActionStep } from '../useActionSteps'

describe('useActionSteps', () => {
  it('initializes on the first step by default or on a valid initialStep', () => {
    const steps: ActionStep[] = [
      { id: 'basics', title: 'Basics' },
      { id: 'details', title: 'Details' },
      { id: 'review', title: 'Review' },
    ]
    const defaultState = useActionSteps(steps)
    expect(defaultState.activeStep.value).toBe('basics')
    expect(defaultState.activeIndex.value).toBe(0)
    expect(defaultState.currentStep.value?.id).toBe('basics')
    expect(defaultState.reached.value).toBe(0)
    expect(defaultState.isFirst.value).toBe(true)
    expect(defaultState.isLast.value).toBe(false)
    expect(defaultState.progressPercent.value).toBe(33)

    const initialState = useActionSteps(steps, { initialStep: 'details' })
    expect(initialState.activeStep.value).toBe('details')
    expect(initialState.activeIndex.value).toBe(1)
    expect(initialState.reached.value).toBe(1)
    expect(initialState.isFirst.value).toBe(false)
    expect(initialState.isLast.value).toBe(false)
    expect(initialState.progressPercent.value).toBe(67)

    const fallbackState = useActionSteps(steps, { initialStep: 'missing' })
    expect(fallbackState.activeStep.value).toBe('basics')
    expect(fallbackState.reached.value).toBe(0)
  })

  it('enforces linear progression while allowing revisiting reached steps', async () => {
    const steps: ActionStep[] = [
      { id: 's1', title: 'Step 1' },
      { id: 's2', title: 'Step 2' },
      { id: 's3', title: 'Step 3' },
    ]
    const state = useActionSteps(steps, { linear: true })

    expect(state.canSelect('s1')).toBe(true)
    expect(state.canSelect('s2')).toBe(false)
    expect(state.canSelect('s3')).toBe(false)
    expect(state.canSelect('unknown')).toBe(false)
    expect(state.goTo('s3')).toBe(false)
    expect(state.activeStep.value).toBe('s1')

    expect(await state.next()).toBe(true)
    expect(state.activeStep.value).toBe('s2')
    expect(state.reached.value).toBe(1)
    expect(state.completedSteps.value.has('s1')).toBe(true)
    expect(state.canSelect('s1')).toBe(true)
    expect(state.canSelect('s2')).toBe(true)
    expect(state.canSelect('s3')).toBe(false)

    // Revisiting an earlier step preserves `reached` so the user can return forward to reached steps.
    expect(state.prev()).toBe(true)
    expect(state.activeStep.value).toBe('s1')
    expect(state.canSelect('s2')).toBe(true)
    expect(state.goTo('s2')).toBe(true)
    expect(state.activeStep.value).toBe('s2')
  })

  it('allows jumping to any step when linear is false and leaves unvisited steps pending', () => {
    const steps: ActionStep[] = [
      { id: 's1', title: 'Step 1' },
      { id: 's2', title: 'Step 2' },
      { id: 's3', title: 'Step 3' },
      { id: 's4', title: 'Step 4' },
    ]
    const state = useActionSteps(steps, { linear: false })

    expect(state.canSelect('s4')).toBe(true)
    expect(state.goTo('s4')).toBe(true)
    expect(state.activeStep.value).toBe('s4')
    expect(state.reached.value).toBe(3)
    expect(state.isLast.value).toBe(true)
    expect(state.progressPercent.value).toBe(100)
    expect(state.stepStatus(steps[0]!, 0)).toBe('pending')
    expect(state.stepStatus(steps[1]!, 1)).toBe('pending')
    expect(state.stepStatus(steps[2]!, 2)).toBe('pending')
    expect(state.stepStatus(steps[3]!, 3)).toBe('current')
  })

  it('marks error, resets validating, and does not advance when validate rejects', async () => {
    const validate = vi.fn(async () => {
      throw new Error('network failed')
    })
    const steps: ActionStep[] = [
      { id: 's1', title: 'Step 1', validate },
      { id: 's2', title: 'Step 2' },
    ]
    const state = useActionSteps(steps)

    await expect(state.next()).rejects.toThrow('network failed')
    expect(state.validating.value).toBe(false)
    expect(state.activeStep.value).toBe('s1')
    expect(state.errorSteps.value.has('s1')).toBe(true)
    expect(state.stepStatus(steps[0]!, 0)).toBe('error')
    expect(state.completedSteps.value.has('s1')).toBe(false)
  })

  it('blocks advancement when async validate fails, guards re-entrancy, and advances when it passes', async () => {
    let resolvePending: ((value: boolean) => void) | undefined
    let valid = false
    const validate = vi.fn(() => new Promise<boolean>((resolve) => {
      resolvePending = resolve
    }))

    const steps: ActionStep[] = [
      { id: 's1', title: 'Step 1', validate },
      { id: 's2', title: 'Step 2' },
    ]
    const state = useActionSteps(steps)

    const firstAttempt = state.next()
    expect(state.validating.value).toBe(true)

    // Re-entrant call while validation is in-flight is rejected without invoking validate again.
    expect(await state.next()).toBe(false)
    expect(validate).toHaveBeenCalledTimes(1)

    resolvePending!(valid)
    expect(await firstAttempt).toBe(false)
    expect(state.validating.value).toBe(false)
    expect(state.activeStep.value).toBe('s1')
    expect(state.errorSteps.value.has('s1')).toBe(true)
    expect(state.stepStatus(steps[0]!, 0)).toBe('error')

    valid = true
    const secondAttempt = state.next()
    resolvePending!(valid)
    expect(await secondAttempt).toBe(true)
    expect(state.validating.value).toBe(false)
    expect(state.activeStep.value).toBe('s2')
    expect(state.errorSteps.value.has('s1')).toBe(false)
    expect(state.completedSteps.value.has('s1')).toBe(true)
    expect(state.stepStatus(steps[0]!, 0)).toBe('complete')
    expect(state.stepStatus(steps[1]!, 1)).toBe('current')
  })

  it('supports optional skip, clears skipped state when later completed, and refuses skip on required or last steps', async () => {
    const steps: ActionStep[] = [
      { id: 's1', title: 'Required' },
      { id: 's2', title: 'Optional', optional: true },
      { id: 's3', title: 'Final', optional: true },
    ]
    const state = useActionSteps(steps)

    expect(state.skip()).toBe(false)
    await state.next()
    expect(state.activeStep.value).toBe('s2')

    expect(state.skip()).toBe(true)
    expect(state.activeStep.value).toBe('s3')
    expect(state.skippedSteps.value.has('s2')).toBe(true)
    expect(state.stepStatus(steps[1]!, 1)).toBe('pending')
    expect(state.reached.value).toBe(2)

    // Cannot skip the last step even if marked optional.
    expect(state.skip()).toBe(false)

    // Going back and completing clears the skipped marker.
    expect(state.goTo('s2')).toBe(true)
    expect(await state.next()).toBe(true)
    expect(state.skippedSteps.value.has('s2')).toBe(false)
    expect(state.completedSteps.value.has('s2')).toBe(true)
    expect(state.stepStatus(steps[1]!, 1)).toBe('complete')
  })

  it('handles markError, clearError, explicit step.status precedence, and jumpToStep for server field errors', () => {
    const steps: ActionStep[] = [
      { id: 's1', title: 'Step 1' },
      { id: 's2', title: 'Step 2', status: 'complete' },
      { id: 's3', title: 'Step 3' },
    ]
    const state = useActionSteps(steps, { linear: true })

    // Explicit status always wins over computed status.
    state.markError('s2')
    expect(state.stepStatus(steps[1]!, 1)).toBe('complete')

    // jumpToStep forces navigation past reached and marks error when requested.
    expect(state.jumpToStep('s3', { markAsError: true })).toBe(true)
    expect(state.activeStep.value).toBe('s3')
    expect(state.reached.value).toBe(2)
    expect(state.errorSteps.value.has('s3')).toBe(true)
    expect(state.stepStatus(steps[2]!, 2)).toBe('error')

    // Jumping back to an earlier step with error mark (server ApiError { field } flow).
    expect(state.jumpToStep('s1', { markAsError: true })).toBe(true)
    expect(state.activeStep.value).toBe('s1')
    expect(state.errorSteps.value.has('s1')).toBe(true)

    state.clearError('s1')
    expect(state.errorSteps.value.has('s1')).toBe(false)
    expect(state.errorSteps.value.has('s3')).toBe(true)

    state.clearError()
    expect(state.errorSteps.value.size).toBe(0)
  })

  it('clamps activeStep and reached cleanly when conditional steps are added or removed', async () => {
    const steps = ref<ActionStep[]>([
      { id: 'a', title: 'A' },
      { id: 'b', title: 'B' },
      { id: 'c', title: 'C' },
    ])
    const state = useActionSteps(steps)

    await state.next()
    await state.next()
    expect(state.activeStep.value).toBe('c')
    expect(state.reached.value).toBe(2)

    // Removing the currently active last step clamps to the new last step.
    steps.value = [
      { id: 'a', title: 'A' },
      { id: 'b', title: 'B' },
    ]
    expect(state.activeStep.value).toBe('b')
    expect(state.activeIndex.value).toBe(1)
    expect(state.reached.value).toBe(1)

    // Inserting a conditional step before the active step keeps the active step and adjusts reached.
    steps.value = [
      { id: 'a', title: 'A' },
      { id: 'x', title: 'Extra' },
      { id: 'b', title: 'B' },
    ]
    expect(state.activeStep.value).toBe('b')
    expect(state.activeIndex.value).toBe(2)
    expect(state.reached.value).toBe(2)

    // Removing all steps and adding them back recovers cleanly.
    steps.value = []
    expect(state.activeStep.value).toBe('')
    expect(state.activeIndex.value).toBe(-1)
    expect(state.currentStep.value).toBeNull()
    expect(state.progressPercent.value).toBe(0)

    steps.value = [{ id: 'fresh', title: 'Fresh' }]
    expect(state.activeStep.value).toBe('fresh')
    expect(state.activeIndex.value).toBe(0)
  })

  it('resets state cleanly to the initial or requested step', async () => {
    const steps: ActionStep[] = [
      { id: 's1', title: 'One', optional: true },
      { id: 's2', title: 'Two' },
      { id: 's3', title: 'Three' },
    ]
    const state = useActionSteps(steps)

    state.skip()
    await state.next()
    state.markError('s3')
    expect(state.activeStep.value).toBe('s3')
    expect(state.skippedSteps.value.has('s1')).toBe(true)
    expect(state.completedSteps.value.has('s2')).toBe(true)
    expect(state.errorSteps.value.has('s3')).toBe(true)

    state.reset()
    expect(state.activeStep.value).toBe('s1')
    expect(state.reached.value).toBe(0)
    expect(state.skippedSteps.value.size).toBe(0)
    expect(state.completedSteps.value.size).toBe(0)
    expect(state.errorSteps.value.size).toBe(0)

    state.reset('s2')
    expect(state.activeStep.value).toBe('s2')
    expect(state.reached.value).toBe(1)
  })

  it('returns declarative status="skipped" when explicitly provided while preserving default behavior when omitted', () => {
    const steps: ActionStep[] = [
      { id: 's1', title: 'Step 1', status: 'complete' },
      { id: 's2', title: 'Step 2', status: 'skipped', testId: 'step-two' },
      { id: 's3', title: 'Step 3' },
    ]
    const state = useActionSteps(steps, { initialStep: 's3', linear: true })

    expect(state.stepStatus(steps[0]!, 0)).toBe('complete')
    expect(state.stepStatus(steps[1]!, 1)).toBe('skipped')
    expect(state.stepStatus(steps[2]!, 2)).toBe('current')

    // Explicit skipped status still takes precedence even if step is active or marked error.
    state.markError('s2')
    expect(state.stepStatus(steps[1]!, 1)).toBe('skipped')
    expect(state.goTo('s2', { force: true })).toBe(true)
    expect(state.stepStatus(steps[1]!, 1)).toBe('skipped')
  })
})

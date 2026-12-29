<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { ModalProps } from '@nuxt/ui'
import SharedProgress from '../data/Progress.vue'
import { useActionSteps, type ActionStep } from '../../../composables/useActionSteps'
import { FORM_ACTIONS_HOST } from '../../../utils/formActions'

defineOptions({ inheritAttrs: false })

const props = withDefaults(defineProps<{
  title: string
  description?: string
  icon?: string
  /** Route-backed mode (all /new pages): opens immediately, owns the route's <h1>, closes via router.push(backTo). */
  backTo?: RouteLocationRaw
  /** State-backed mode (when backTo is omitted): controlled via v-model:open. */
  open?: boolean
  /** Semantic width tier: md (760px), lg (960px, default), xl (1160px), scaled by --liwan-ui-scale. */
  size?: 'md' | 'lg' | 'xl'
  /** Optional step definitions. Omitted or <= 1 step renders a single-step modal with no stepper chrome. */
  steps?: readonly ActionStep[]
  /** Active step id (controlled via v-model:step, or managed internally when omitted). */
  step?: string
  /** 'auto': top horizontal stepper for 2-4 steps, start-side rail for 5+ steps. */
  stepLayout?: 'auto' | 'top' | 'rail'
  /** Linear step progression (default true): cannot skip ahead past unvalidated steps; can revisit reached steps. */
  linear?: boolean
  /** Show Skip button on steps marked optional. */
  allowSkip?: boolean
  /** When true with steps, renders standardized Cancel/Previous/Skip/Next/Submit footer automatically. */
  managedFooter?: boolean
  submitLabel?: string
  submitIcon?: string
  cancelLabel?: string
  nextLabel?: string
  previousLabel?: string
  pending?: boolean
  submitDisabled?: boolean
  /** For state-backed mode (without backTo): warns before discarding unsaved edits on dismiss. */
  dirty?: boolean
  dismissible?: boolean
  /** Visually hides the header bar while keeping title/description in the DOM for dialog accessibility. */
  hideHeader?: boolean
  /** External completion percentage override (clamped 0..100). */
  progress?: number
  /** Accessible label override for step progress bars. */
  progressLabel?: string
  /** Display text override for the rail header progress counter. */
  progressText?: string
  railTestId?: string
  progressTestId?: string
  closeTestId?: string
  testId?: string
}>(), {
  open: true,
  size: 'lg',
  stepLayout: 'auto',
  linear: true,
  allowSkip: false,
  managedFooter: false,
  pending: false,
  submitDisabled: false,
  dirty: false,
  dismissible: true,
  hideHeader: false,
  closeTestId: 'action-modal-close',
})

const emit = defineEmits<{
  'update:open': [value: boolean]
  'update:step': [stepId: string]
  'step-change': [stepId: string, index: number]
  'submit': []
  'cancel': []
  'skip': [stepId: string]
}>()

const { t } = useI18n()
const router = useRouter()
const slots = useSlots()
const attrs = useAttrs()

const isRouteBacked = computed(() => props.backTo !== undefined)
const routeOpen = ref(true)
const confirmDiscardOpen = ref(false)
const modalOpen = computed(() => (isRouteBacked.value ? routeOpen.value : props.open))

const footerTarget = ref<HTMLElement | null>(null)
const footerActions = ref(0)
provide(FORM_ACTIONS_HOST, { target: footerTarget, active: footerActions })

if (isRouteBacked.value) {
  usePageHeader(() => props.title)
}

// Mount-time, not setup-time: the server and the first client render keep the page's <h1>, then it steps down.
let unregisterModal: (() => void) | undefined
onMounted(() => {
  if (isRouteBacked.value) unregisterModal = registerActionModal()
})
onBeforeUnmount(() => unregisterModal?.())

watch(() => props.open, (isOpen) => {
  if (!isOpen) confirmDiscardOpen.value = false
})

const stepList = computed<readonly ActionStep[]>(() => props.steps ?? [])
const hasSteps = computed(() => stepList.value.length >= 2)
const effectiveLayout = computed<'top' | 'rail'>(() => (
  props.stepLayout === 'rail' || (props.stepLayout === 'auto' && stepList.value.length >= 5)
    ? 'rail'
    : 'top'
))

const stepsState = useActionSteps(stepList, {
  initialStep: props.step,
  linear: () => props.linear,
})
const {
  activeStep,
  activeIndex,
  currentStep,
  isFirst,
  isLast,
  validating,
  skippedSteps,
  progressPercent,
  stepStatus,
  canSelect,
  markError,
  clearError,
  reset,
} = stepsState

watch([() => props.step, stepList], ([nextId]) => {
  if (nextId && nextId !== activeStep.value) {
    stepsState.goTo(nextId, { force: true })
  }
}, { flush: 'sync' })

const bodyRef = ref<HTMLElement | null>(null)

watch(activeStep, (nextId, prevId) => {
  if (!nextId || nextId === prevId) return
  if (props.step !== nextId) emit('update:step', nextId)
  emit('step-change', nextId, activeIndex.value)
  if (typeof window !== 'undefined' && bodyRef.value) {
    bodyRef.value.scrollTop = 0
    if (typeof bodyRef.value.focus === 'function') {
      bodyRef.value.focus({ preventScroll: true })
    }
  }
})

// The #header slot replaces UModal's DialogTitle, so reka's aria-labelledby would point at nothing.
// reka merges these content attributes after its own so the dialog is named by our visible heading.
const titleId = useId()
const descriptionId = useId()
const resolvedTestId = computed(() => props.testId ?? (typeof attrs['data-testid'] === 'string' ? attrs['data-testid'] : 'action-modal'))
const dialogContent = computed<NonNullable<ModalProps['content']> & {
  'aria-labelledby': string
  'aria-describedby'?: string
  'data-testid': string
}>(() => ({
  'aria-labelledby': titleId,
  'aria-describedby': props.description ? descriptionId : undefined,
  'data-testid': resolvedTestId.value,
}))

const discardDialogContent: NonNullable<ModalProps['content']> & { 'data-testid': string } = {
  'data-testid': 'action-modal-unsaved-dialog',
}

const showManagedFooter = computed(() => props.managedFooter && hasSteps.value && !slots.footer && footerActions.value === 0)
const showFooter = computed(() => footerActions.value > 0 || Boolean(slots.footer) || (props.managedFooter && hasSteps.value))
const busy = computed(() => props.pending || validating.value)
const resolvedProgress = computed(() => (
  props.progress !== undefined
    ? Math.min(100, Math.max(0, Math.round(props.progress)))
    : progressPercent.value
))
const resolvedProgressLabel = computed(() => props.progressLabel ?? t('app.stepProgress'))
const resolvedProgressText = computed(() => props.progressText ?? `${activeIndex.value + 1}/${stepList.value.length}`)

const modalUi = computed(() => ({
  overlay: 'liwan-action-modal-overlay',
  content: `liwan-action-modal liwan-action-modal--${props.size} divide-y-0 p-0`,
  header: props.hideHeader
    ? 'sr-only p-0 border-0 min-h-0'
    : 'shrink-0 border-b border-default px-4 py-3.5 sm:px-6 min-h-0',
  body: 'flex min-h-0 flex-1 flex-col overflow-hidden p-0 sm:p-0',
  footer: showFooter.value
    ? 'liwan-action-modal-footer-surface shrink-0 border-t border-default px-4 py-3 sm:px-6'
    : 'hidden',
}))

const stepperItems = computed(() => stepList.value.map((stepItem, index) => {
  const status = stepStatus(stepItem, index)
  const skipped = status === 'skipped' || (skippedSteps.value.has(stepItem.id) && status !== 'current' && status !== 'error')
  const triggerClass = status === 'error'
    ? 'bg-status-danger-soft text-status-danger-foreground group-data-[state=active]:bg-status-danger-soft group-data-[state=active]:text-status-danger-foreground group-data-[state=completed]:bg-status-danger-soft group-data-[state=completed]:text-status-danger-foreground ring-1 ring-error'
    : skipped
      ? 'bg-muted text-muted group-data-[state=completed]:bg-muted group-data-[state=completed]:text-muted'
      : status === 'complete'
        ? 'bg-status-success-soft text-status-success-foreground group-data-[state=completed]:bg-status-success-soft group-data-[state=completed]:text-status-success-foreground'
        : undefined
  return {
    value: stepItem.id,
    title: stepItem.title,
    description: stepItem.description,
    icon: stepItem.icon,
    disabled: !canSelect(stepItem.id) || busy.value,
    stepStatus: status,
    skipped,
    stepNumber: index + 1,
    ui: triggerClass ? { trigger: triggerClass } : undefined,
  }
}))

function railBadgeState(stepItem: ActionStep, index: number): string {
  const status = stepStatus(stepItem, index)
  if (status === 'error') return 'error'
  if (status === 'current') return 'current'
  if (status === 'skipped' || skippedSteps.value.has(stepItem.id)) return 'skipped'
  return status
}

function railBadgeClass(stepItem: ActionStep, index: number): string {
  const state = railBadgeState(stepItem, index)
  if (state === 'error') return 'bg-status-danger-soft text-status-danger-foreground ring-1 ring-error'
  if (state === 'complete') return 'bg-status-success-soft text-status-success-foreground'
  if (state === 'current') return 'bg-primary text-inverted'
  return 'bg-muted text-muted'
}

const resolvedSubmitLabel = computed(() => props.submitLabel ?? (isRouteBacked.value ? t('app.create') : t('app.finish')))

async function requestClose() {
  if (busy.value) return
  if (isRouteBacked.value) {
    routeOpen.value = true
    // A guard that keeps the page (unsaved changes) resolves with a failure. A navigation that happened closes the
    // modal now, so it does not sit there while the target page is still loading.
    const failure = await router.push(props.backTo!)
    routeOpen.value = Boolean(failure)
    if (!failure) emit('cancel')
    return
  }
  if (props.dirty && !confirmDiscardOpen.value) {
    confirmDiscardOpen.value = true
    return
  }
  confirmDiscardOpen.value = false
  emit('update:open', false)
  emit('cancel')
}

function confirmDiscard() {
  confirmDiscardOpen.value = false
  emit('update:open', false)
  emit('cancel')
}

async function onOpenUpdate(next: boolean) {
  if (next) {
    if (isRouteBacked.value) routeOpen.value = true
    else emit('update:open', true)
    return
  }
  await requestClose()
}

function onStepperSelect(value: string | number | undefined) {
  if (busy.value) return
  if (typeof value === 'string') {
    stepsState.goTo(value)
    return
  }
  if (typeof value === 'number') {
    const target = stepList.value[value]
    if (target) stepsState.goTo(target.id)
  }
}

async function handleNext(): Promise<boolean> {
  if (busy.value) return false
  try {
    return await stepsState.next()
  } catch (error) {
    console.error('[ActionModal] Step validation failed', error)
    return false
  }
}

function handlePrev(): boolean {
  if (busy.value) return false
  return stepsState.prev()
}

function handleSkip(): boolean {
  if (busy.value) return false
  const skippedId = activeStep.value
  const moved = stepsState.skip()
  if (moved && skippedId) emit('skip', skippedId)
  return moved
}

function handleGoTo(id: string, opts?: { force?: boolean }): boolean {
  if (busy.value) return false
  return stepsState.goTo(id, opts)
}

function handleJumpToStep(id: string, opts?: { markAsError?: boolean }): boolean {
  return stepsState.jumpToStep(id, opts)
}

async function handleFinalSubmit() {
  if (busy.value || props.submitDisabled) return
  if (hasSteps.value) {
    let ok = false
    try {
      ok = await stepsState.next()
    } catch (error) {
      console.error('[ActionModal] Step validation failed', error)
      return
    }
    if (!ok) return
  }
  emit('submit')
}

const slotContext = computed(() => ({
  step: activeStep.value,
  stepIndex: activeIndex.value,
  isFirst: isFirst.value,
  isLast: isLast.value,
  validating: validating.value,
  next: handleNext,
  prev: handlePrev,
  skip: handleSkip,
  goTo: handleGoTo,
  close: requestClose,
}))

defineExpose({
  next: handleNext,
  prev: handlePrev,
  goTo: handleGoTo,
  skip: handleSkip,
  jumpToStep: handleJumpToStep,
  markError,
  clearError,
  reset,
  activeStep,
  activeIndex,
})
</script>

<template>
  <UModal
    :open="modalOpen"
    :title="title"
    :description="description"
    :dismissible="dismissible && !busy"
    :content="dialogContent"
    :ui="modalUi"
    @update:open="onOpenUpdate"
  >
    <template #header>
      <div class="flex min-w-0 flex-1 items-start gap-3">
        <span
          v-if="!hideHeader && icon"
          data-slot="action-modal-icon"
          aria-hidden="true"
          class="liwan-icon-tile liwan-icon-tile--md mt-0.5"
          data-tint="ink"
        >
          <UIcon :name="icon" class="size-4.5" />
        </span>
        <div class="min-w-0 flex-1">
          <div class="flex flex-wrap items-center gap-2">
            <component :is="isRouteBacked ? 'h1' : 'h2'" :id="titleId" class="truncate text-lg font-semibold text-highlighted">
              {{ title }}
            </component>
            <slot v-if="!hideHeader" name="header-extra" v-bind="slotContext" />
          </div>
          <p v-if="description" :id="descriptionId" class="mt-0.5 text-sm text-muted">
            {{ description }}
          </p>
        </div>
        <div
          v-if="!hideHeader && hasSteps && effectiveLayout === 'rail'"
          data-slot="action-modal-rail-progress"
          class="hidden shrink-0 items-center gap-2.5 self-center md:flex"
        >
          <SharedProgress class="w-24" :value="resolvedProgress" size="sm" :label="resolvedProgressLabel" />
          <span :data-testid="progressTestId" class="text-xs font-semibold tabular-nums text-muted">
            {{ resolvedProgressText }}
          </span>
        </div>
        <slot v-if="!hideHeader" name="header-actions" v-bind="slotContext" />
        <UButton
          v-if="!hideHeader"
          icon="i-lucide-x"
          color="neutral"
          variant="ghost"
          square
          class="shrink-0"
          :disabled="busy"
          :aria-label="t('app.close')"
          :data-testid="closeTestId"
          @click="requestClose"
        />
      </div>
    </template>

    <template #body>
      <!-- Mobile compact step bar -->
      <div
        v-if="hasSteps && currentStep"
        data-slot="action-modal-mobile-stepper"
        class="shrink-0 border-b border-default bg-elevated/40 px-4 py-2.5 md:hidden"
        aria-live="polite"
      >
        <div class="mb-1.5 flex items-center justify-between gap-2 text-xs font-semibold text-highlighted">
          <span class="truncate">
            {{ t('app.stepOf', { current: activeIndex + 1, total: stepList.length, title: currentStep.title }) }}
          </span>
          <span v-if="currentStep.optional" class="shrink-0 font-normal text-muted">
            {{ t('app.stepOptional') }}
          </span>
        </div>
        <SharedProgress :value="resolvedProgress" size="sm" :label="resolvedProgressLabel" />
      </div>

      <!-- Desktop top horizontal stepper (2-4 steps or stepLayout="top") -->
      <div
        v-if="hasSteps && effectiveLayout === 'top'"
        data-slot="action-modal-top-stepper"
        class="hidden shrink-0 border-b border-default bg-elevated/40 px-6 py-3 md:block"
      >
        <UStepper
          :model-value="activeStep"
          :items="stepperItems"
          :linear="false"
          size="sm"
          orientation="horizontal"
          class="liwan-action-modal-stepper"
          @update:model-value="onStepperSelect"
        >
          <template #indicator="{ item }">
            <UIcon v-if="item.stepStatus === 'error'" name="i-lucide-alert-circle" class="size-4" aria-hidden="true" />
            <UIcon v-else-if="item.skipped" name="i-lucide-minus" class="size-3.5" aria-hidden="true" />
            <UIcon v-else-if="item.stepStatus === 'complete'" name="i-lucide-check" class="size-3.5" aria-hidden="true" />
            <UIcon v-else-if="item.icon" :name="item.icon" class="size-4" aria-hidden="true" />
            <span v-else>{{ item.stepNumber }}</span>
          </template>
        </UStepper>
      </div>

      <!-- Main workspace: optional start-side vertical rail + scrollable body -->
      <div class="flex min-h-0 flex-1">
        <nav
          v-if="hasSteps && effectiveLayout === 'rail'"
          :aria-label="t('app.stepsNav')"
          data-slot="action-modal-rail"
          :data-testid="railTestId"
          class="liwan-action-modal-rail hidden shrink-0 flex-col gap-1 overflow-y-auto border-e border-default bg-elevated/40 p-3 md:flex md:w-60"
        >
          <button
            v-for="(stepItem, index) in stepList"
            :key="stepItem.id"
            type="button"
            :aria-current="activeStep === stepItem.id ? 'step' : undefined"
            :disabled="!canSelect(stepItem.id) || busy"
            :data-testid="stepItem.testId"
            :data-step-id="stepItem.id"
            :data-step-status="stepStatus(stepItem, index)"
            class="flex w-full items-center gap-2.5 rounded-control px-2.5 py-2 text-start text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:cursor-not-allowed disabled:opacity-50 motion-reduce:transition-none"
            :class="activeStep === stepItem.id
              ? 'bg-default font-semibold text-highlighted ring ring-default'
              : 'text-toned hover:bg-muted/70 hover:text-highlighted'"
            @click="handleGoTo(stepItem.id)"
          >
            <span
              data-slot="step-badge"
              :data-status="railBadgeState(stepItem, index)"
              class="grid size-6 shrink-0 place-items-center rounded-inner text-xs font-semibold tabular-nums"
              :class="railBadgeClass(stepItem, index)"
              aria-hidden="true"
            >
              <UIcon v-if="railBadgeState(stepItem, index) === 'error'" name="i-lucide-alert-circle" class="size-3.5" />
              <UIcon v-else-if="railBadgeState(stepItem, index) === 'skipped'" name="i-lucide-minus" class="size-3.5" />
              <UIcon v-else-if="railBadgeState(stepItem, index) === 'complete'" name="i-lucide-check" class="size-3.5" />
              <span v-else>{{ index + 1 }}</span>
            </span>
            <span class="min-w-0 flex-1">
              <span class="block truncate">{{ stepItem.title }}</span>
              <span v-if="stepItem.optional" class="block text-xs font-normal text-muted">
                {{ t('app.stepOptional') }}
              </span>
            </span>
            <UIcon v-if="stepItem.icon" :name="stepItem.icon" class="ms-auto size-4 shrink-0 text-muted" aria-hidden="true" />
          </button>
        </nav>

        <div
          ref="bodyRef"
          tabindex="-1"
          data-slot="action-modal-body"
          class="min-h-0 flex-1 overflow-y-auto p-4 focus:outline-none sm:p-6"
        >
          <slot v-if="hasSteps && activeStep && $slots[`step-${activeStep}`]" :name="`step-${activeStep}`" v-bind="slotContext" />
          <slot v-else v-bind="slotContext" />
        </div>
      </div>
    </template>

    <template #footer>
      <div
        ref="footerTarget"
        data-slot="action-modal-footer"
        class="liwan-action-modal-footer flex w-full flex-wrap items-center justify-between gap-2"
      >
        <slot name="footer" v-bind="slotContext" />
        <template v-if="showManagedFooter">
          <div class="flex flex-wrap items-center gap-2">
            <UButton
              v-if="isFirst"
              type="button"
              color="neutral"
              variant="outline"
              :disabled="busy"
              :label="cancelLabel ?? t('app.cancel')"
              data-testid="action-modal-cancel"
              @click="requestClose"
            />
            <template v-else>
              <UButton
                type="button"
                color="neutral"
                variant="outline"
                icon="i-lucide-arrow-left"
                :ui="{ leadingIcon: 'rtl:rotate-180' }"
                :disabled="busy"
                :label="previousLabel ?? t('states.previous')"
                data-testid="action-modal-prev"
                @click="handlePrev"
              />
              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                :disabled="busy"
                :label="cancelLabel ?? t('app.cancel')"
                data-testid="action-modal-cancel"
                @click="requestClose"
              />
            </template>
          </div>
          <div class="ms-auto flex flex-wrap items-center gap-2">
            <UButton
              v-if="allowSkip && currentStep?.optional && !isLast"
              type="button"
              color="neutral"
              variant="ghost"
              :disabled="busy"
              :label="t('app.skip')"
              data-testid="action-modal-skip"
              @click="handleSkip"
            />
            <UButton
              v-if="!isLast"
              type="button"
              color="primary"
              trailing-icon="i-lucide-arrow-right"
              :ui="{ trailingIcon: 'rtl:rotate-180' }"
              :loading="validating"
              :disabled="busy"
              :label="nextLabel ?? t('states.next')"
              data-testid="action-modal-next"
              @click="handleNext"
            />
            <UButton
              v-else
              type="button"
              color="primary"
              :icon="submitIcon ?? 'i-lucide-check'"
              :loading="busy"
              :disabled="submitDisabled || busy"
              :label="resolvedSubmitLabel"
              data-testid="action-modal-submit"
              @click="handleFinalSubmit"
            />
          </div>
        </template>
      </div>
    </template>
  </UModal>

  <UModal
    v-if="!isRouteBacked"
    :open="confirmDiscardOpen"
    :title="t('app.unsavedChangesTitle')"
    :description="t('app.unsavedChanges')"
    :close="false"
    :content="discardDialogContent"
    :ui="{ content: 'z-[150] max-w-md', overlay: 'z-[149]' }"
    @update:open="next => { if (!next) confirmDiscardOpen = false }"
  >
    <template #footer>
      <div class="flex w-full flex-wrap justify-end gap-2">
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          data-testid="action-modal-discard-stay"
          @click="confirmDiscardOpen = false"
        >
          {{ t('app.stay') }}
        </UButton>
        <UButton
          type="button"
          data-testid="action-modal-discard-confirm"
          @click="confirmDiscard"
        >
          {{ t('app.discardAndLeave') }}
        </UButton>
      </div>
    </template>
  </UModal>
</template>

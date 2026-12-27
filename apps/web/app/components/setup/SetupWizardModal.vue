<script setup lang="ts">
import { defineAsyncComponent, type Component } from 'vue'
import SharedErrorState from '@liwan/ui/app/components/shared/feedback/ErrorState.vue'
import { SETUP_STEP_KEYS, type SetupOutcome, type SetupStepKey } from '@liwan/contracts'
import SetupCompleteView from '@/components/setup/SetupCompleteView.vue'
import SetupWelcomeView from '@/components/setup/SetupWelcomeView.vue'
import {
  canUseSetup,
  firstOpenStep,
  handledSteps,
  SETUP_STEP_COUNT,
  SETUP_STEP_ICONS,
  setupIsOpen,
  setupTargetAccess,
} from '@/composables/setup/setupSteps'
import { useChangeSetupProgress, useSetupProgress } from '@/composables/setup/useSetupProgress'
import { isSetupSaas, useSetupWizard } from '@/composables/setup/useSetupWizard'

// Share warm-up and render requests; keep failures local to the affected step.
function deferredStep<T extends Component>(loader: () => Promise<{ default: T }>) {
  let pending: Promise<{ default: T }> | undefined
  const failed = ref(false)
  const load = () => pending ??= loader().catch((error: unknown) => {
    pending = undefined
    failed.value = true
    throw error
  })
  return { component: defineAsyncComponent({ loader: load, errorComponent: SharedErrorState }), load, failed }
}

const stepBodies = {
  company: deferredStep(() => import('@/components/setup/SetupCompanyStep.vue')),
  apps: deferredStep(() => import('@/components/setup/SetupAppsStep.vue')),
  capacity: deferredStep(() => import('@/components/setup/SetupCapacityStep.vue')),
  access: deferredStep(() => import('@/components/setup/SetupAccessStep.vue')),
  team: deferredStep(() => import('@/components/setup/SetupTeamStep.vue')),
  channels: deferredStep(() => import('@/components/setup/SetupChannelsStep.vue')),
  contacts: deferredStep(() => import('@/components/setup/SetupContactsStep.vue')),
}
const SetupCompanyStep = stepBodies.company.component
const SetupAppsStep = stepBodies.apps.component
const SetupCapacityStep = stepBodies.capacity.component
const SetupAccessStep = stepBodies.access.component
const SetupTeamStep = stepBodies.team.component
const SetupChannelsStep = stepBodies.channels.component
const SetupContactsStep = stepBodies.contacts.component

// First-entry welcome screen + interactive 7-step setup wizard modal (DESIGN.md §5).
// Mounted once in layouts/default.vue; opened automatically on first entry for fresh root-company admins,
// or anytime from the top bar setup pill (`SetupHeaderBar`) or `/setup`.
const { t } = useI18n()
const { me } = useMe()
const { branding } = useBranding()
const route = useRoute()
const hydrated = useHydrated()

const allowed = computed(() => canUseSetup(me.value))
const { data: progress } = useSetupProgress(allowed)
const change = useChangeSetupProgress()
const {
  open,
  view,
  activeStep,
  closeWizard,
  startWizard,
  goToStep,
  goNext,
  goPrev,
  maybeAutoOpen,
} = useSetupWizard()

const activeStepLoadFailed = computed(() => stepBodies[activeStep.value].failed.value)

const isSaas = computed(() => me.value !== null && isSetupSaas(me.value.commercial?.mode))
const companyName = computed(() => me.value?.company?.name ?? branding.value?.name ?? '')
const doneCount = computed(() => (progress.value ? handledSteps(progress.value) : 0))
const progressPercent = computed(() => Math.round((doneCount.value / SETUP_STEP_COUNT) * 100))
const outcomes = computed(() => new Map((progress.value?.steps ?? []).map(step => [step.key, step.outcome])))

const channelsAccess = computed(() => setupTargetAccess(me.value, 'channels', { commercialEnabled: isSaas.value }))
const contactsAccess = computed(() => setupTargetAccess(me.value, 'contacts', { commercialEnabled: isSaas.value }))

watch(
  [hydrated, progress, () => me.value?.company?.id, () => me.value?.id, () => route.path],
  ([isHydrated, currentProgress, companyId, userId, path]) => {
    if (!isHydrated || !allowed.value) return
    maybeAutoOpen(currentProgress, companyId, userId, path)
  },
  { immediate: true },
)

// Welcome remains immediate; warm only the next body, without mounting its forms or queries.
watch([hydrated, allowed, open, progress, view, activeStep], () => {
  if (!hydrated.value || !allowed.value || !open.value || !setupIsOpen(progress.value) || view.value === 'complete') return
  const step = view.value === 'welcome' ? firstOpenStep(progress.value) : activeStep.value
  if (!step) return
  void stepBodies[step].load().catch((error: unknown) => {
    console.error(`[setup] Could not preload ${step} step`, error)
  })
}, { immediate: true })

watch(() => route.fullPath, () => {
  if (open.value) handleClose()
})

watch(open, (isOpen) => {
  if (!isOpen) change.reset?.()
})

watch(view, () => {
  change.reset?.()
})

function retryStepLoad() {
  stepBodies[activeStep.value].failed.value = false
}

function selectStep(step: SetupStepKey) {
  if (change.isPending.value) return
  change.reset?.()
  goToStep(step)
}

function handlePrev() {
  if (change.isPending.value) return
  change.reset?.()
  goPrev()
}

function handleClose() {
  change.reset?.()
  closeWizard()
}

function markAndAdvance(step: SetupStepKey, outcome: SetupOutcome) {
  if (change.isPending.value) return
  change.mutate({ step, outcome }, {
    onSuccess: (updated) => {
      if (updated.complete) view.value = 'complete'
      else goNext()
    },
  })
}

function finishSetup() {
  if (change.isPending.value) return
  change.mutate({ closed: true }, {
    onSuccess: () => {
      handleClose()
    },
  })
}

const modalTitle = computed(() => {
  if (view.value === 'welcome') return t('setup.welcome.title')
  if (view.value === 'complete') return t('setup.complete.title')
  return t(`setup.steps.${activeStep.value}.title`)
})
</script>

<template>
  <UModal
    v-if="allowed && setupIsOpen(progress)"
    v-model:open="open"
    :title="modalTitle"
    :description="t('setup.description')"
    :ui="{ content: 'sm:max-w-4xl max-h-[min(860px,calc(100dvh-2rem))] gap-0 divide-y-0 overflow-hidden rounded-surface p-0' }"
  >
    <template #content>
      <div class="flex max-h-[min(860px,calc(100dvh-2rem))] flex-col overflow-hidden bg-default" data-testid="setup-wizard-modal">
        <!-- Welcome Screen -->
        <div v-if="view === 'welcome'" class="overflow-y-auto">
          <SetupWelcomeView
            :progress="progress"
            :company-name="companyName"
            @start="startWizard(progress)"
            @later="handleClose()"
          />
        </div>

        <!-- Complete View -->
        <div v-else-if="view === 'complete'" class="overflow-y-auto">
          <SetupCompleteView
            :progress="progress"
            :busy="change.isPending.value"
            :error="change.isError.value"
            @finish="finishSetup"
            @review="step => selectStep(step)"
            @close="handleClose()"
          />
        </div>

        <!-- Interactive 7-Step Workspace -->
        <template v-else>
          <header class="flex shrink-0 items-center justify-between gap-4 border-b border-default px-5 py-3.5">
            <div class="flex min-w-0 flex-1 flex-col gap-1.5 sm:flex-row sm:items-center sm:gap-4">
              <h2 class="truncate text-base font-bold text-highlighted">{{ t('setup.title') }}</h2>
              <div class="flex items-center gap-2.5">
                <SharedProgress class="w-28" :value="progressPercent" size="sm" :label="t('setup.progressLabel')" />
                <span class="text-xs font-semibold text-muted tabular-nums" data-testid="setup-modal-progress">
                  {{ t('setup.progress', { done: doneCount, total: SETUP_STEP_COUNT }, SETUP_STEP_COUNT) }}
                </span>
              </div>
            </div>
            <div class="flex shrink-0 items-center gap-1">
              <UButton
                color="neutral"
                variant="ghost"
                size="sm"
                icon="i-lucide-arrow-left"
                :ui="{ leadingIcon: 'rtl:rotate-180' }"
                :label="t('setup.actions.previous')"
                :disabled="!hydrated || change.isPending.value"
                data-testid="setup-modal-prev"
                @click="handlePrev()"
              />
              <UButton
                color="neutral"
                variant="ghost"
                square
                icon="i-lucide-x"
                :aria-label="t('app.close')"
                :disabled="!hydrated"
                data-testid="setup-modal-close"
                @click="handleClose()"
              />
            </div>
          </header>

          <div class="flex min-h-0 flex-1 flex-col md:flex-row">
            <!-- Step Navigation Rail -->
            <nav
              :aria-label="t('setup.title')"
              class="flex shrink-0 gap-1 overflow-x-auto border-b border-default bg-elevated/40 p-2.5 md:w-56 md:flex-col md:overflow-x-visible md:overflow-y-auto md:border-b-0 md:border-e"
              data-testid="setup-wizard-rail"
            >
              <button
                v-for="(key, index) in SETUP_STEP_KEYS"
                :key="key"
                type="button"
                :aria-current="activeStep === key ? 'step' : undefined"
                :disabled="!hydrated || change.isPending.value"
                :data-testid="`setup-rail-${key}`"
                class="flex shrink-0 items-center gap-2.5 rounded-control px-2.5 py-2 text-start text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-50 motion-reduce:transition-none md:w-full"
                :class="activeStep === key
                  ? 'bg-default font-semibold text-highlighted ring ring-default'
                  : 'text-toned hover:bg-muted/70 hover:text-highlighted'"
                @click="selectStep(key)"
              >
                <span
                  class="grid size-6 shrink-0 place-items-center rounded-inner text-xs font-semibold tabular-nums"
                  :class="outcomes.get(key) === 'done'
                    ? 'bg-status-success-soft text-status-success-foreground'
                    : activeStep === key
                      ? 'bg-primary text-inverted'
                      : 'bg-muted text-muted'"
                  aria-hidden="true"
                >
                  <UIcon v-if="outcomes.get(key) === 'done'" name="i-lucide-check" class="size-3.5" />
                  <UIcon v-else-if="outcomes.get(key) === 'skipped'" name="i-lucide-minus" class="size-3.5" />
                  <span v-else>{{ index + 1 }}</span>
                </span>
                <span class="truncate">{{ t(`setup.steps.${key}.title`) }}</span>
                <UIcon :name="SETUP_STEP_ICONS[key]" class="ms-auto hidden size-4 shrink-0 text-muted md:inline-block" aria-hidden="true" />
              </button>
            </nav>

            <!-- Active Step Content -->
            <div class="min-h-0 flex-1 overflow-y-auto p-5 sm:p-6">
              <UAlert
                v-if="change.isError.value"
                color="error"
                variant="subtle"
                icon="i-lucide-circle-alert"
                role="alert"
                :title="t('setup.failed')"
                class="mb-4"
                data-testid="setup-modal-error"
              />

              <SharedErrorState
                v-if="activeStepLoadFailed"
                data-testid="setup-step-load-error"
                @retry="retryStepLoad"
              />
              <SetupCompanyStep
                v-else-if="activeStep === 'company'"
                :busy="change.isPending.value"
                @done="markAndAdvance('company', 'done')"
                @skip="markAndAdvance('company', 'skipped')"
                @navigate="handleClose()"
              />
              <SetupAppsStep
                v-else-if="activeStep === 'apps'"
                :busy="change.isPending.value"
                @done="markAndAdvance('apps', 'done')"
                @skip="markAndAdvance('apps', 'skipped')"
                @navigate="handleClose()"
              />
              <SetupCapacityStep
                v-else-if="activeStep === 'capacity'"
                :busy="change.isPending.value"
                @done="markAndAdvance('capacity', 'done')"
                @skip="markAndAdvance('capacity', 'skipped')"
                @back-to-apps="selectStep('apps')"
                @navigate="handleClose()"
              />
              <SetupAccessStep
                v-else-if="activeStep === 'access'"
                :busy="change.isPending.value"
                @done="markAndAdvance('access', 'done')"
                @skip="markAndAdvance('access', 'skipped')"
                @navigate="handleClose()"
              />
              <SetupTeamStep
                v-else-if="activeStep === 'team'"
                :busy="change.isPending.value"
                @done="markAndAdvance('team', 'done')"
                @skip="markAndAdvance('team', 'skipped')"
                @navigate="handleClose()"
              />
              <SetupChannelsStep
                v-else-if="activeStep === 'channels'"
                :access="channelsAccess"
                :is-saas="isSaas"
                :busy="change.isPending.value"
                @done="markAndAdvance('channels', 'done')"
                @skip="markAndAdvance('channels', 'skipped')"
                @go-apps="selectStep('apps')"
                @navigate="handleClose()"
              />
              <SetupContactsStep
                v-else-if="activeStep === 'contacts'"
                :access="contactsAccess"
                :is-saas="isSaas"
                :busy="change.isPending.value"
                @done="markAndAdvance('contacts', 'done')"
                @skip="markAndAdvance('contacts', 'skipped')"
                @go-apps="selectStep('apps')"
                @navigate="handleClose()"
              />
            </div>
          </div>
        </template>
      </div>
    </template>
  </UModal>
</template>

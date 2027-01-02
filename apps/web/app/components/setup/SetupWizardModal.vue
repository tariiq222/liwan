<script setup lang="ts">
import { defineAsyncComponent, type Component } from 'vue'
import type { ShellNotice } from '@/utils/shellNotices'
import SharedErrorState from '@liwan/ui/app/components/shared/feedback/ErrorState.vue'
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import { SETUP_STEP_KEYS, type SetupOutcome, type SetupStepKey } from '@liwan/contracts'
import SetupCompleteView from '@/components/setup/SetupCompleteView.vue'
import SetupWelcomeView from '@/components/setup/SetupWelcomeView.vue'
import SetupDemoAppsView from '@/components/setup/SetupDemoAppsView.vue'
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

const props = defineProps<{ demoNotice?: ShellNotice | null }>()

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

const isDemo = computed(() => me.value?.platform?.is_demo === true)
const shell = useShellModel()
const allowed = computed(() => isDemo.value || canUseSetup(me.value))
const { data: progress } = useSetupProgress(() => allowed.value && !isDemo.value)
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
  openWizard,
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
  [hydrated, progress, () => me.value?.company?.id, () => me.value?.id, () => route.path, isDemo, shell.railPins.hasSaved],
  ([isHydrated, currentProgress, companyId, userId, path]) => {
    if (!isHydrated || !allowed.value) return
    if (isDemo.value) {
      if (!shell.railPins.hasSaved.value && companyId && userId) openWizard({ view: 'welcome' })
      return
    }
    maybeAutoOpen(currentProgress, companyId, userId, path)
  },
  { immediate: true },
)

// Welcome remains immediate; warm only the next body, without mounting its forms or queries.
watch([hydrated, allowed, open, progress, view, activeStep], () => {
  if (isDemo.value || !hydrated.value || !allowed.value || !open.value || !setupIsOpen(progress.value) || view.value === 'complete') return
  const step = view.value === 'welcome' ? firstOpenStep(progress.value) : activeStep.value
  if (!step) return
  void stepBodies[step].load().catch((error: unknown) => {
    console.error(`[setup] Could not preload ${step} step`, error)
  })
}, { immediate: true })

watch(() => route.fullPath, () => {
  if (open.value && !isDemo.value) handleClose()
})

watch(open, (isOpen) => {
  if (!isOpen) change.reset?.()
})

watch(view, () => {
  change.reset?.()
})

const SETUP_STEP_SET: ReadonlySet<string> = new Set(SETUP_STEP_KEYS)
function isSetupStepKey(step: string): step is SetupStepKey {
  return SETUP_STEP_SET.has(step)
}

const wizardSteps = computed<ActionStep[]>(() => SETUP_STEP_KEYS.map((key) => {
  const outcome = outcomes.value.get(key)
  const status = outcome === 'done' ? 'complete' : outcome === 'skipped' ? 'skipped' : undefined
  return {
    id: key,
    title: t(`setup.steps.${key}.title`),
    icon: SETUP_STEP_ICONS[key],
    status,
    testId: `setup-rail-${key}`,
  }
}))

function retryStepLoad() {
  stepBodies[activeStep.value].failed.value = false
}

function selectStep(step: SetupStepKey) {
  if (change.isPending.value) return
  change.reset?.()
  goToStep(step)
}

function onStepUpdate(step: string) {
  if (isSetupStepKey(step)) selectStep(step)
}

function onOpenUpdate(next: boolean) {
  if (!next) handleClose()
}

function handlePrev() {
  if (change.isPending.value) return
  change.reset?.()
  goPrev()
}

function handleClose() {
  if (isDemo.value && !shell.railPins.hasSaved.value) shell.railPins.replace([])
  if (!isDemo.value) change.reset?.()
  closeWizard()
}

function markAndAdvance(step: SetupStepKey, outcome: SetupOutcome) {
  if (isDemo.value || change.isPending.value) return
  change.mutate({ step, outcome }, {
    onSuccess: (updated) => {
      if (updated.complete) view.value = 'complete'
      else goNext()
    },
  })
}

function finishSetup() {
  if (isDemo.value || change.isPending.value) return
  change.mutate({ closed: true }, {
    onSuccess: () => {
      handleClose()
    },
  })
}

function skipDemoApps() {
  if (!hydrated.value || !isDemo.value) return
  if (!shell.railPins.hasSaved.value) shell.railPins.replace([])
  closeWizard()
}

function saveDemoApps(ids: string[]) {
  if (!hydrated.value || !isDemo.value) return
  shell.railPins.replace(ids)
  closeWizard()
}

const modalTitle = computed(() => {
  if (isDemo.value) return t('setup.demoApps.title')
  if (view.value === 'welcome') return t('setup.welcome.title')
  if (view.value === 'complete') return t('setup.complete.title')
  return t('setup.title')
})
</script>

<template>
  <SharedActionModal
    v-if="allowed && (isDemo || setupIsOpen(progress))"
    :open="open"
    :title="modalTitle"
    :description="isDemo ? t('setup.demoApps.description') : view === 'step' ? undefined : t('setup.description')"
    size="xl"
    :hide-header="isDemo || view !== 'step'"
    :steps="!isDemo && view === 'step' ? wizardSteps : undefined"
    :step="!isDemo && view === 'step' ? activeStep : undefined"
    step-layout="rail"
    :linear="false"
    :pending="!hydrated || change.isPending.value"
    :progress="isDemo ? undefined : progressPercent"
    :progress-label="t('setup.progressLabel')"
    :progress-text="t('setup.progress', { done: doneCount, total: SETUP_STEP_COUNT }, SETUP_STEP_COUNT)"
    progress-test-id="setup-modal-progress"
    rail-test-id="setup-wizard-rail"
    close-test-id="setup-modal-close"
    test-id="setup-wizard-modal"
    @update:open="onOpenUpdate"
    @update:step="onStepUpdate"
  >
    <template #header-actions>
      <UButton
        v-if="!isDemo && view === 'step'"
        type="button"
        color="neutral"
        variant="ghost"
        size="sm"
        class="shrink-0"
        icon="i-lucide-arrow-left"
        :ui="{ leadingIcon: 'rtl:rotate-180' }"
        :label="t('setup.actions.previous')"
        :disabled="!hydrated || change.isPending.value"
        data-testid="setup-modal-prev"
        @click="handlePrev()"
      />
    </template>

    <div v-if="isDemo" class="-m-4 sm:-m-6">
      <SetupDemoAppsView
        :key="`${me?.company?.id}:${me?.id}`"
        :applications="shell.rail.value.applications"
        :initial-pins="shell.railPins.pins.value"
        :time-remaining="props.demoNotice?.key === 'demo_active' ? String(props.demoNotice.params.time) : undefined"
        :ending-soon="props.demoNotice?.severity === 'warning'"
        :read-only="props.demoNotice?.messageKey === 'demo.notice.activeReadOnly'"
        :can-request-quote="Boolean(props.demoNotice?.action)"
        @save="saveDemoApps"
        @skip="skipDemoApps"
        @close="handleClose()"
      />
    </div>

    <!-- Welcome Screen -->
    <div v-else-if="setupIsOpen(progress) && view === 'welcome'" class="-m-4 sm:-m-6">
      <SetupWelcomeView
        :progress="progress"
        :company-name="companyName"
        @start="startWizard(progress)"
        @later="handleClose()"
      />
    </div>

    <!-- Complete View -->
    <div v-else-if="setupIsOpen(progress) && view === 'complete'" class="-m-4 sm:-m-6">
      <SetupCompleteView
        :progress="progress"
        :busy="change.isPending.value"
        :error="change.isError.value"
        @finish="finishSetup"
        @review="step => selectStep(step)"
        @close="handleClose()"
      />
    </div>

    <!-- Active Step Content -->
    <template v-else-if="setupIsOpen(progress)">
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
    </template>
  </SharedActionModal>
</template>

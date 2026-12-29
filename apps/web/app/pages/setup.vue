<script setup lang="ts">
import type { SetupOutcome, SetupStepKey } from '@liwan/contracts'
import SetupStepItem from '@/components/setup/SetupStepItem.vue'
import { handledVisibleSteps, isBranchSession, isVisibleSetupComplete, SETUP_STEP_COUNT, setupTargetAccess, visibleSetupSteps } from '@/composables/setup/setupSteps'
import { useChangeSetupProgress, useSetupProgress } from '@/composables/setup/useSetupProgress'
import { isSetupSaas, useSetupWizard } from '@/composables/setup/useSetupWizard'

// The first-run checklist: seven steps, each linking to the page that owns its work, with done and skip, and a finish
// action that closes the wizard. The route is open to whoever holds `settings.company.manage` (the route guard); the
// wizard belongs to the root company, so a branch session gets the "not available here" state and sends no request.
type PendingAction =
  | { kind: 'closed'; source: 'header' | 'complete' }
  | { kind: 'step'; step: SetupStepKey; action: SetupOutcome | 'reopen' }
  | null

const { t } = useI18n()
const { me, ready } = useMe()
await ready
const isDemo = computed(() => me.value?.platform?.is_demo === true)
const title = computed(() => t(isDemo.value ? 'setup.demoApps.title' : 'setup.title'))
usePageHeader(() => title.value)
useHead(() => ({ title: `${title.value} — ${t('app.productName')}` }))
const hydrated = useHydrated()
const inBranch = computed(() => isBranchSession(me.value))
const commercialEnabled = computed(() => me.value !== null && isSetupSaas(me.value.commercial?.mode))
const { data: progress, isLoading, error, refetch } = useSetupProgress(() => !isDemo.value && !inBranch.value)
const change = useChangeSetupProgress()
const { openWizard } = useSetupWizard()
const pending = ref<PendingAction>(null)
const closed = computed(() => progress.value?.closed_at != null)
const steps = computed(() => (progress.value ? visibleSetupSteps(me.value, progress.value, { commercialEnabled: commercialEnabled.value }) : []))
const total = computed(() => steps.value.length || SETUP_STEP_COUNT)
const complete = computed(() => (progress.value ? (steps.value.length > 0 ? isVisibleSetupComplete(me.value, progress.value, { commercialEnabled: commercialEnabled.value }) : progress.value.complete === true) : false))
const done = computed(() => (progress.value ? handledVisibleSteps(me.value, progress.value, { commercialEnabled: commercialEnabled.value }) : 0))

function toggleClosed() {
  if (isDemo.value || change.isPending.value) return
  pending.value = { kind: 'closed', source: 'header' }
  change.mutate({ closed: !closed.value }, { onSettled: () => { pending.value = null } })
}

function finishAndGoHome() {
  if (isDemo.value || change.isPending.value) return
  pending.value = { kind: 'closed', source: 'complete' }
  change.mutate({ closed: true }, {
    onSuccess: () => { void navigateTo('/') },
    onSettled: () => { pending.value = null },
  })
}

function stepChange(step: SetupStepKey, outcome: SetupOutcome | null) {
  if (isDemo.value || change.isPending.value) return
  pending.value = { kind: 'step', step, action: outcome ?? 'reopen' }
  change.mutate({ step, outcome }, { onSettled: () => { pending.value = null } })
}
</script>

<template>
  <SharedPageContainer data-testid="setup-page">
    <SharedPageHeader :title="title" :description="t(isDemo ? 'setup.demoApps.description' : 'setup.description')" icon="i-lucide-list-checks">
      <template #actions>
        <UButton
          v-if="!isDemo && progress && !closed"
          color="neutral"
          variant="outline"
          icon="i-lucide-sparkles"
          :label="t('setup.actions.openInteractive')"
          :disabled="!hydrated"
          class="pointer-coarse:min-h-11"
          data-testid="setup-open-wizard"
          @click="openWizard({ progress })"
        />
        <UButton
          v-if="!isDemo && progress"
          :color="closed || complete ? 'neutral' : 'primary'"
          :variant="closed || complete ? 'outline' : 'solid'"
          :label="closed ? t('setup.actions.reopenWizard') : t('setup.actions.finish')"
          :loading="pending?.kind === 'closed' && pending.source === 'header'"
          :disabled="!hydrated || change.isPending.value"
          class="pointer-coarse:min-h-11"
          data-testid="setup-toggle-closed"
          @click="toggleClosed"
        />
      </template>
    </SharedPageHeader>
    <div v-if="isDemo" class="flex flex-wrap gap-3">
      <UButton :label="t('setup.demoApps.open')" :disabled="!hydrated" data-testid="setup-demo-open" @click="openWizard({ view: 'welcome' })" />
      <UButton to="/apps" color="neutral" variant="outline" :label="t('setup.demoApps.allApps')" />
    </div>
    <SharedEmptyState
      v-else-if="inBranch"
      icon="i-lucide-building-2"
      bordered
      :title="t('setup.branch.title')"
      :description="t('setup.branch.description')"
      data-testid="setup-branch"
    >
      <template #action>
        <UButton to="/" color="neutral" variant="outline" :label="t('setup.actions.goHome')" class="pointer-coarse:min-h-11" data-testid="setup-branch-home" />
      </template>
    </SharedEmptyState>
    <SharedPageState v-else :loading="isLoading" :error="error" @retry="refetch()">
      <template v-if="progress">
        <div class="flex flex-col gap-2" data-testid="setup-progress">
          <p class="text-sm font-medium text-highlighted tabular-nums">{{ t('setup.progress', { done, total }, total) }}</p>
          <SharedProgress :value="steps.length ? (done / steps.length) * 100 : 0" size="md" :label="t('setup.progressLabel')" />
        </div>
        <UAlert
          v-if="complete && !closed"
          color="success"
          variant="subtle"
          icon="i-lucide-circle-check"
          role="status"
          :title="t('setup.complete.title')"
          :description="t('setup.complete.description')"
          data-testid="setup-complete"
        >
          <template #actions>
            <UButton
              :label="t('setup.actions.finishAndGoHome')"
              :loading="pending?.kind === 'closed' && pending.source === 'complete'"
              :disabled="!hydrated || change.isPending.value"
              class="pointer-coarse:min-h-11"
              data-testid="setup-finish-home"
              @click="finishAndGoHome"
            />
          </template>
        </UAlert>
        <SharedEmptyState
          v-if="closed"
          compact
          bordered
          :title="t('setup.closed.title')"
          :description="t('setup.closed.description')"
          data-testid="setup-closed"
        >
          <template #action>
            <UButton to="/" :label="t('setup.actions.goHome')" class="pointer-coarse:min-h-11" data-testid="setup-closed-home" />
          </template>
        </SharedEmptyState>
        <UAlert
          v-if="change.isError.value"
          color="error"
          variant="subtle"
          icon="i-lucide-circle-alert"
          role="alert"
          :title="t('setup.failed')"
          data-testid="setup-failed"
        />
        <ol class="flex flex-col gap-(--liwan-gap-card)" :aria-label="t('setup.title')">
          <SetupStepItem
            v-for="(step, index) in steps"
            :key="step.key"
            :step-key="step.key"
            :index="index + 1"
            :outcome="step.outcome"
            :access="setupTargetAccess(me, step.key, { commercialEnabled })"
            :busy="change.isPending.value"
            :loading-action="pending?.kind === 'step' && pending.step === step.key ? pending.action : null"
            :disabled="closed"
            @change="outcome => stepChange(step.key, outcome)"
          />
        </ol>
      </template>
    </SharedPageState>
  </SharedPageContainer>
</template>

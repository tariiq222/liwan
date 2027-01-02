<script setup lang="ts">
import { canUseSetup, handledSteps, SETUP_STEP_COUNT, setupIsOpen } from '@/composables/setup/setupSteps'
import { useSetupProgress } from '@/composables/setup/useSetupProgress'
import { useSetupWizard } from '@/composables/setup/useSetupWizard'

// Compact top-bar setup completion pill visible while initial setup is open for root-company admins.
// Replaces the old SetupHomeCard on `/`; clicking opens the interactive multi-step SetupWizardModal.
const { t } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const isDemo = computed(() => me.value?.platform?.is_demo === true)
const { data: progress } = useSetupProgress(() => !isDemo.value && canUseSetup(me.value))
const { openWizard } = useSetupWizard()

const done = computed(() => (progress.value ? handledSteps(progress.value) : 0))
const percent = computed(() => Math.round((done.value / SETUP_STEP_COUNT) * 100))
const label = computed(() => (progress.value?.complete ? t('setup.header.completeLabel') : t('setup.header.label')))
const fraction = computed(() => `${done.value}/${SETUP_STEP_COUNT}`)
const ariaLabel = computed(() => `${label.value} — ${t('setup.progress', { done: done.value, total: SETUP_STEP_COUNT }, SETUP_STEP_COUNT)}`)

function handleOpen() {
  if (!hydrated.value || !progress.value) return
  openWizard({ progress: progress.value })
}
</script>

<template>
  <UButton
    v-if="isDemo"
    color="neutral"
    variant="outline"
    icon="i-lucide-layout-grid"
    :aria-label="t('setup.demoApps.open')"
    :title="t('setup.demoApps.open')"
    :disabled="!hydrated"
    class="shrink-0 pointer-coarse:min-h-11 pointer-coarse:min-w-11"
    data-testid="setup-demo-header"
    @click="openWizard({ view: 'welcome' })"
  >
    <span class="hidden lg:inline">{{ t('setup.demoApps.open') }}</span>
  </UButton>
  <button
    v-else-if="setupIsOpen(progress)"
    type="button"
    :disabled="!hydrated"
    :aria-label="ariaLabel"
    data-testid="setup-header-bar"
    class="inline-flex h-(--liwan-bar-tile) shrink-0 items-center gap-2 rounded-control border border-default bg-default px-2.5 text-sm font-medium text-highlighted transition-colors hover:bg-muted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-50 motion-reduce:transition-none sm:px-3"
    @click="handleOpen"
  >
    <UIcon
      :name="progress.complete ? 'i-lucide-circle-check' : 'i-lucide-rocket'"
      class="size-4 shrink-0"
      :class="progress.complete ? 'text-status-success-foreground' : 'text-primary'"
      aria-hidden="true"
    />
    <span class="hidden max-w-36 truncate lg:inline" data-testid="setup-header-label">{{ label }}</span>
    <span class="hidden w-14 sm:inline-block" aria-hidden="true">
      <SharedProgress :value="percent" size="sm" :tone="progress.complete ? 'success' : 'primary'" :label="t('setup.progressLabel')" />
    </span>
    <span
      dir="ltr"
      class="rounded-inner bg-muted px-1.5 py-0.5 text-xs font-semibold tabular-nums text-highlighted"
      data-testid="setup-header-progress"
    >{{ fraction }}</span>
  </button>
</template>

<script setup lang="ts">
import { canUseSetup, handledVisibleSteps, isVisibleSetupComplete, SETUP_PATH, SETUP_STEP_COUNT, setupIsOpen, visibleSetupSteps } from '@/composables/setup/setupSteps'
import { useSetupProgress } from '@/composables/setup/useSetupProgress'

// A compact card on home while first-run setup is open: progress out of the tenant's visible setup steps and a link
// to /setup, never a redirect. Only a user the route admits asks for the progress at all; a refusal (a branch session)
// leaves the card out.
const { t } = useI18n()
const { me } = useMe()
const { data: progress } = useSetupProgress(() => canUseSetup(me.value))
const visibleSteps = computed(() => (progress.value ? visibleSetupSteps(me.value, progress.value) : []))
const total = computed(() => visibleSteps.value.length || SETUP_STEP_COUNT)
const done = computed(() => (progress.value ? handledVisibleSteps(me.value, progress.value) : 0))
const complete = computed(() => (progress.value ? (visibleSteps.value.length > 0 ? isVisibleSetupComplete(me.value, progress.value) : progress.value.complete === true) : false))
</script>

<template>
  <section
    v-if="setupIsOpen(progress)"
    :aria-label="complete ? t('setup.home.completeTitle') : t('setup.home.title')"
    class="flex flex-col gap-(--liwan-gap-card) rounded-card ring ring-default bg-default p-(--liwan-card-pad) md:flex-row md:items-center md:justify-between"
    data-testid="setup-home-card"
  >
    <div class="min-w-0">
      <h2 class="text-base font-semibold text-highlighted">{{ complete ? t('setup.home.completeTitle') : t('setup.home.title') }}</h2>
      <p class="mt-1 text-sm text-muted">{{ complete ? t('setup.home.completeDescription') : t('setup.home.description') }}</p>
      <div class="mt-3 flex items-center gap-3">
        <SharedProgress class="w-40" :value="visibleSteps.length ? (done / visibleSteps.length) * 100 : 0" :label="t('setup.progressLabel')" />
        <span class="text-sm font-medium text-highlighted tabular-nums" data-testid="setup-home-progress">{{ t('setup.progress', { done, total }, total) }}</span>
      </div>
    </div>
    <UButton
      :to="SETUP_PATH"
      :label="complete ? t('setup.home.finish') : t('setup.home.open')"
      class="pointer-coarse:min-h-11"
      data-testid="setup-home-open"
    />
  </section>
</template>

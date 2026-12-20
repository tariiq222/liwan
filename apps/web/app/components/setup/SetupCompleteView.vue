<script setup lang="ts">
import type { SetupProgress, SetupStepKey } from '@liwan/contracts'
import { handledSteps, SETUP_STEP_COUNT } from '@/composables/setup/setupSteps'

const props = defineProps<{
  progress: SetupProgress
  busy: boolean
  error: boolean
}>()
const emit = defineEmits<{
  finish: []
  review: [step: SetupStepKey]
  close: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()

const doneCount = computed(() => props.progress.steps.filter(step => step.outcome === 'done').length)
const skippedCount = computed(() => props.progress.steps.filter(step => step.outcome === 'skipped').length)
const handledCount = computed(() => handledSteps(props.progress))
const TONES = { todo: 'neutral', done: 'success', skipped: 'neutral' } as const
</script>

<template>
  <div class="flex flex-col gap-6 p-6 sm:p-8" data-testid="setup-complete-view">
    <div class="flex items-start justify-between gap-4">
      <span class="grid size-12 place-items-center rounded-card bg-status-success-soft text-status-success-foreground" aria-hidden="true">
        <UIcon name="i-lucide-circle-check" class="size-6" />
      </span>
      <UButton
        color="neutral"
        variant="ghost"
        square
        icon="i-lucide-x"
        :aria-label="t('app.close')"
        :disabled="!hydrated || props.busy"
        data-testid="setup-complete-close"
        @click="emit('close')"
      />
    </div>

    <div class="space-y-1.5">
      <h2 class="font-display text-2xl font-bold text-highlighted">{{ t('setup.complete.title') }}</h2>
      <p class="text-sm leading-relaxed text-muted">{{ t('setup.complete.modalDescription') }}</p>
      <p class="text-xs font-medium text-toned tabular-nums" data-testid="setup-complete-summary">
        {{ t('setup.complete.summary', { done: doneCount, skipped: skippedCount, handled: handledCount, total: SETUP_STEP_COUNT }) }}
      </p>
    </div>

    <UAlert
      v-if="props.error"
      color="error"
      variant="subtle"
      icon="i-lucide-circle-alert"
      role="alert"
      :title="t('setup.failed')"
      data-testid="setup-complete-error"
    />

    <ul class="divide-y divide-default rounded-card border border-default bg-default">
      <li
        v-for="(step, index) in props.progress.steps"
        :key="step.key"
        class="flex items-center justify-between gap-3 px-4 py-2.5"
      >
        <div class="flex min-w-0 items-center gap-2.5">
          <span class="text-xs font-medium text-muted tabular-nums">{{ index + 1 }}.</span>
          <span class="truncate text-sm font-medium text-highlighted">{{ t(`setup.steps.${step.key}.title`) }}</span>
        </div>
        <div class="flex shrink-0 items-center gap-2">
          <SharedStatusBadge
            :tone="TONES[step.outcome ?? 'todo']"
            :label="t(`setup.state.${step.outcome ?? 'todo'}`)"
            size="sm"
          />
          <UButton
            color="neutral"
            variant="ghost"
            size="xs"
            :label="t('setup.complete.editStep')"
            :disabled="!hydrated || props.busy"
            @click="emit('review', step.key)"
          />
        </div>
      </li>
    </ul>

    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
      <UButton
        color="neutral"
        variant="outline"
        :label="t('setup.complete.keepOpen')"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-complete-keep"
        @click="emit('close')"
      />
      <UButton
        color="primary"
        :label="t('setup.actions.finish')"
        :loading="props.busy"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-complete-finish"
        @click="emit('finish')"
      />
    </div>
  </div>
</template>

<script setup lang="ts">
import { SETUP_STEP_KEYS, type SetupProgress } from '@liwan/contracts'
import { SETUP_STEP_ICONS } from '@/composables/setup/setupSteps'

const props = defineProps<{
  progress?: SetupProgress
  companyName?: string
}>()
const emit = defineEmits<{
  start: []
  later: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()

const headline = computed(() => (
  props.companyName?.trim()
    ? t('setup.welcome.titleNamed', { company: props.companyName.trim() })
    : t('setup.welcome.title')
))

const outcomeMap = computed(() => new Map((props.progress?.steps ?? []).map(step => [step.key, step.outcome])))
</script>

<template>
  <div class="flex flex-col gap-6 p-6 sm:p-8" data-testid="setup-welcome-view">
    <div class="flex items-start justify-between gap-4">
      <SharedBrandWordmark size="md" />
      <UButton
        color="neutral"
        variant="ghost"
        square
        icon="i-lucide-x"
        :aria-label="t('app.close')"
        :disabled="!hydrated"
        data-testid="setup-welcome-close"
        @click="emit('later')"
      />
    </div>

    <div class="space-y-2">
      <span class="inline-flex items-center gap-1.5 rounded-inner bg-primary/10 px-2.5 py-1 text-xs font-semibold text-primary">
        <UIcon name="i-lucide-sparkles" class="size-3.5" aria-hidden="true" />
        {{ t('setup.welcome.badge') }}
      </span>
      <h2 class="font-display text-2xl font-bold text-highlighted">{{ headline }}</h2>
      <p class="text-sm leading-relaxed text-muted">{{ t('setup.welcome.subtitle') }}</p>
    </div>

    <ol class="grid gap-2.5 sm:grid-cols-2" :aria-label="t('setup.title')">
      <li
        v-for="(key, index) in SETUP_STEP_KEYS"
        :key="key"
        class="flex items-center gap-3 rounded-control border border-default bg-elevated/40 px-3 py-2.5"
      >
        <span
          class="grid size-8 shrink-0 place-items-center rounded-inner"
          :class="outcomeMap.get(key) === 'done'
            ? 'bg-status-success-soft text-status-success-foreground'
            : 'bg-primary/10 text-primary'"
          aria-hidden="true"
        >
          <UIcon :name="outcomeMap.get(key) === 'done' ? 'i-lucide-check' : SETUP_STEP_ICONS[key]" class="size-4" />
        </span>
        <div class="min-w-0 flex-1">
          <p class="truncate text-sm font-semibold text-highlighted">
            <span class="me-1 text-xs font-normal text-muted tabular-nums">{{ index + 1 }}.</span>
            {{ t(`setup.steps.${key}.title`) }}
          </p>
          <p class="truncate text-xs text-muted">{{ t(`setup.steps.${key}.purpose`) }}</p>
        </div>
      </li>
    </ol>

    <div class="flex flex-wrap items-center justify-between gap-3 border-t border-default pt-4">
      <p class="text-xs text-muted">{{ t('setup.welcome.resumeHint') }}</p>
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          color="neutral"
          variant="outline"
          :label="t('setup.welcome.later')"
          :disabled="!hydrated"
          class="pointer-coarse:min-h-11"
          data-testid="setup-welcome-later"
          @click="emit('later')"
        />
        <UButton
          color="primary"
          :label="t('setup.welcome.start')"
          :disabled="!hydrated"
          class="pointer-coarse:min-h-11"
          data-testid="setup-welcome-start"
          @click="emit('start')"
        />
      </div>
    </div>
  </div>
</template>

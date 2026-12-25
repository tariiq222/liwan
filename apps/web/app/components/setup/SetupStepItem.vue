<script setup lang="ts">
import type { SetupOutcome, SetupStepKey } from '@liwan/contracts'
import type { SetupTargetAccess } from '@/composables/setup/setupSteps'

// One step of the first-run checklist: its visual step number (1..6), purpose, state, the action that opens the page
// owning its work (or a neutral note when unavailable), and done/skip/reopen controls while the wizard is open.
const props = withDefaults(defineProps<{
  stepKey: SetupStepKey
  index: number
  outcome: SetupOutcome | null
  access: SetupTargetAccess
  busy: boolean
  loadingAction?: SetupOutcome | 'reopen' | null
  disabled?: boolean
}>(), {
  loadingAction: null,
  disabled: false,
})
const emit = defineEmits<{ change: [outcome: SetupOutcome | null] }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const state = computed(() => props.outcome ?? 'todo')
const TONES = { todo: 'neutral', done: 'success', skipped: 'neutral' } as const
// A step the viewer lacks the capability for names who holds it (the system administrator is never given an application's capabilities), and stays skippable.
const note = computed(() => {
  if (props.access.kind === 'open') return null
  if (props.access.kind === 'support') return t('subscription.support.title')
  const holder = `setup.steps.${props.stepKey}.holder`
  return props.access.kind === 'permission' && te(holder) ? t('setup.notes.permissionHolder', { holder: t(holder) }) : t(`setup.notes.${props.access.kind}`)
})
</script>

<template>
  <li
    :data-testid="`setup-step-${props.stepKey}`"
    :data-state="state"
    class="flex flex-col gap-(--liwan-gap-card) rounded-card ring ring-default bg-default p-(--liwan-card-pad) md:flex-row md:items-center md:justify-between"
  >
    <div class="flex min-w-0 items-start gap-3">
      <span
        class="grid size-8 shrink-0 place-items-center rounded-inner text-sm font-semibold tabular-nums"
        :class="props.outcome === 'done'
          ? 'bg-status-success-soft text-status-success-foreground'
          : props.outcome === 'skipped'
            ? 'bg-elevated text-muted'
            : 'bg-primary/10 text-primary'"
        aria-hidden="true"
        data-testid="setup-step-indicator"
      >
        <UIcon v-if="props.outcome === 'done'" name="i-lucide-check" class="size-4" />
        <UIcon v-else-if="props.outcome === 'skipped'" name="i-lucide-minus" class="size-4" />
        <span v-else>{{ props.index }}</span>
      </span>
      <div class="min-w-0">
        <div class="flex flex-wrap items-center gap-2">
          <h2 class="text-base font-semibold text-highlighted">{{ t(`setup.steps.${props.stepKey}.title`) }}</h2>
          <SharedStatusBadge :tone="TONES[state]" :label="t(`setup.state.${state}`)" size="sm" data-testid="setup-step-state" />
        </div>
        <p v-if="props.access.kind !== 'support'" class="mt-1 text-sm text-muted">{{ t(`setup.steps.${props.stepKey}.purpose`) }}</p>
        <p v-if="note && props.outcome === null && !props.disabled" class="mt-1 text-sm text-muted" data-testid="setup-step-note">{{ note }}</p>
      </div>
    </div>
    <div class="flex flex-wrap items-center gap-2">
      <UButton
        v-if="props.access.kind === 'open'"
        :to="props.access.to"
        color="neutral"
        variant="outline"
        :label="t(`setup.steps.${props.stepKey}.action`)"
        class="pointer-coarse:min-h-11"
        data-testid="setup-step-open"
      />
      <template v-if="!props.disabled">
        <template v-if="props.outcome === null">
          <UButton
            color="primary"
            variant="soft"
            :label="t('setup.actions.done')"
            :loading="props.loadingAction === 'done'"
            :disabled="!hydrated || props.busy"
            class="pointer-coarse:min-h-11"
            data-testid="setup-step-done"
            @click="emit('change', 'done')"
          />
          <UButton
            color="neutral"
            variant="ghost"
            :label="t('setup.actions.skip')"
            :loading="props.loadingAction === 'skipped'"
            :disabled="!hydrated || props.busy"
            class="pointer-coarse:min-h-11"
            data-testid="setup-step-skip"
            @click="emit('change', 'skipped')"
          />
        </template>
        <UButton
          v-else
          color="neutral"
          variant="ghost"
          :label="t('setup.actions.reopen')"
          :loading="props.loadingAction === 'reopen'"
          :disabled="!hydrated || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-step-reopen"
          @click="emit('change', null)"
        />
      </template>
    </div>
  </li>
</template>

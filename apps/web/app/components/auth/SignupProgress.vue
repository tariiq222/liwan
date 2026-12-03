<script setup lang="ts">
import type { SignupStatus } from '@/utils/subscription'

// The preparing screen's bar and step timeline. `stage` is the step the control plane is working on; the steps before it are
// done and the ones after it wait. The bar sits at the middle of the current step, so it never reads 0% or 100% while working.
const STAGES = ['database', 'company', 'subscription', 'access'] as const satisfies readonly NonNullable<SignupStatus['stage']>[]
const props = defineProps<{ stage: NonNullable<SignupStatus['stage']> }>()
const { t } = useI18n()
const current = computed(() => STAGES.indexOf(props.stage))
const percent = computed(() => Math.round(((current.value + 0.5) / STAGES.length) * 100))
const steps = computed(() => STAGES.map((id, index) => ({
  id,
  position: index + 1,
  status: index < current.value ? 'done' : index === current.value ? 'now' : 'wait',
})))
</script>

<template>
  <div class="grid gap-6" data-testid="signup-progress">
    <div class="grid gap-2">
      <SharedProgress :value="percent" size="md" :label="t('signup.preparing.progressLabel')" />
      <p class="text-sm text-muted tabular-nums">{{ t('signup.preparing.progress', { percent }) }}</p>
    </div>
    <ol class="grid divide-y divide-default">
      <li v-for="item in steps" :key="item.id" class="flex items-center gap-4 py-3.5" :data-status="item.status" :aria-current="item.status === 'now' ? 'step' : undefined">
        <span
          class="grid size-7 shrink-0 place-items-center rounded-full text-sm"
          :class="{
            'bg-success text-white': item.status === 'done',
            'border-2 border-primary border-t-transparent motion-safe:animate-spin': item.status === 'now',
            'border-2 border-default text-muted': item.status === 'wait',
          }"
        >
          <UIcon v-if="item.status === 'done'" name="i-lucide-check" class="size-4" aria-hidden="true" />
          <template v-else-if="item.status === 'wait'">{{ item.position }}</template>
        </span>
        <span class="grid">
          <span :class="item.status === 'wait' ? 'text-muted' : 'font-medium text-highlighted'">{{ t(`signup.preparing.stages.${item.id}`) }}</span>
          <small v-if="item.status === 'now'" class="text-sm text-muted">{{ t('signup.preparing.stageNow') }}</small>
        </span>
      </li>
    </ol>
  </div>
</template>

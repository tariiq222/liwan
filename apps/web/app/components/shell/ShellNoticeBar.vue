<script setup lang="ts">
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import type { ShellNotice, ShellNoticeSeverity } from '@/utils/shellNotices'

// The one notice above the page content, the subscription's or a demo's countdown (selection and dismissal rules live in `useShellNotice`).
// It draws exactly the notice it is given: its text, its one action, and a close button only when the notice allows it.
const props = defineProps<{ notice: ShellNotice }>()
const emit = defineEmits<{ dismiss: [] }>()
const { t } = useI18n()
const titleId = useId()
const timeLabelId = useId()

const ICONS: Record<ShellNoticeSeverity, string> = { error: 'i-lucide-lock', warning: 'i-lucide-triangle-alert', info: 'i-lucide-info' }
// Params named `date` are ISO calendar days; the rest are plain numbers.
const message = computed(() => {
  const { date, ...rest } = props.notice.params
  // A message with plural forms (days left) picks its form from the day count.
  const named = date === undefined ? rest : { ...rest, date: formatDate(String(date)) }
  return typeof rest.days === 'number' ? t(props.notice.messageKey, named, rest.days) : t(props.notice.messageKey, named)
})
const actions = computed(() => props.notice.action
  ? [{ label: t(props.notice.action.labelKey), to: props.notice.action.to, color: props.notice.severity, variant: 'solid' as const }]
  : undefined)
</script>

<template>
  <section
    v-if="notice.key === 'demo_active'"
    data-testid="shell-notice"
    :data-notice="notice.key"
    :aria-labelledby="titleId"
    class="flex flex-col gap-(--liwan-gap-card) rounded-card bg-elevated p-(--liwan-card-pad-dense) ring ring-default md:flex-row md:items-center"
  >
    <div class="min-w-0 flex-1 space-y-2">
      <div class="flex flex-wrap items-center gap-2">
        <h2 :id="titleId" data-testid="demo-notice-title" class="text-base font-semibold text-highlighted">
          {{ t('demo.notice.title') }}
        </h2>
        <span v-if="notice.severity === 'warning'" data-testid="demo-notice-ending" class="inline-flex items-center gap-1 text-xs font-medium liwan-status-text-warning">
          <UIcon name="i-lucide-timer" class="size-4 shrink-0" aria-hidden="true" />
          {{ t('demo.notice.endingSoon') }}
        </span>
      </div>
      <p data-testid="demo-notice-safety" class="text-sm text-toned">{{ t('demo.notice.active') }}</p>
      <p v-if="notice.messageKey === 'demo.notice.activeReadOnly'" data-testid="demo-notice-read-only" class="text-sm font-medium text-highlighted">
        {{ t('demo.notice.activeReadOnly') }}
      </p>
    </div>
    <!-- The shell refreshes this clock; a live region would announce every tick. -->
    <div role="group" :aria-labelledby="timeLabelId" class="flex shrink-0 items-center justify-between gap-4 rounded-control bg-default px-4 py-2 ring ring-default md:flex-col md:items-start md:gap-1">
      <span :id="timeLabelId" data-testid="demo-notice-time-label" class="text-xs text-muted">{{ t('demo.notice.timeRemaining') }}</span>
      <span data-testid="demo-notice-time" dir="ltr" class="text-2xl leading-none font-semibold text-primary tabular-nums">{{ notice.params.time }}</span>
    </div>
    <UButton
      v-if="notice.action"
      data-testid="demo-notice-action"
      :to="notice.action.to"
      color="primary"
      variant="solid"
      size="lg"
      class="w-full shrink-0 justify-center gap-2 py-4 md:w-auto md:py-2"
    >
      {{ t(notice.action.labelKey) }}
      <UIcon name="i-lucide-arrow-right" class="size-4.5 shrink-0 rtl:rotate-180" aria-hidden="true" />
    </UButton>
  </section>
  <UAlert
    v-else
    data-testid="shell-notice"
    :data-notice="notice.key"
    :role="notice.severity === 'error' ? 'alert' : 'status'"
    :color="notice.severity"
    variant="subtle"
    :icon="ICONS[notice.severity]"
    :description="message"
    :actions="actions"
    :close="notice.dismissible !== false"
    @update:open="emit('dismiss')"
  />
</template>

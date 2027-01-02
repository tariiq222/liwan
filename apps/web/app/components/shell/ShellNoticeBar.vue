<script setup lang="ts">
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import type { ShellNotice, ShellNoticeSeverity } from '@/utils/shellNotices'

// Subscription notices stay above page content. A demo gets a compact, portaled countdown that reopens the welcome summary.
// Selection, expiry and dismissal rules remain in useShellNotice.
const props = defineProps<{ notice: ShellNotice; summaryOpen?: boolean }>()
const emit = defineEmits<{ dismiss: []; reopen: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const actionModalOpen = useActionModalOpen()
const portalTarget = shallowRef<HTMLElement | null>(null)
onMounted(() => { portalTarget.value = document.body })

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
  <Teleport v-if="notice.key === 'demo_active' && portalTarget" :to="portalTarget">
    <UButton
      v-if="!actionModalOpen && !summaryOpen"
      data-testid="demo-edge-tab"
      :data-notice="notice.key"
      color="primary"
      variant="solid"
      :disabled="!hydrated"
      :aria-label="t('demo.notice.reopen', { time: notice.params.time })"
      class="fixed end-0 top-1/2 z-40 flex w-(--liwan-control-h-xl) -translate-y-1/2 flex-col gap-2 rounded-e-none rounded-s-control px-1 py-4 shadow-sm"
      @click="emit('reopen')"
    >
      <UIcon name="i-lucide-timer" class="size-5 shrink-0" aria-hidden="true" />
      <span data-testid="demo-notice-time" dir="ltr" class="text-sm font-semibold tabular-nums">{{ notice.params.time }}</span>
      <UIcon v-if="notice.severity === 'warning'" data-testid="demo-notice-ending" name="i-lucide-triangle-alert" class="size-4" :aria-label="t('demo.notice.endingSoon')" />
      <UIcon v-if="notice.messageKey === 'demo.notice.activeReadOnly'" data-testid="demo-notice-read-only" name="i-lucide-eye" class="size-4" :aria-label="t('demo.notice.activeReadOnly')" />
    </UButton>
  </Teleport>
  <UAlert
    v-else-if="notice.key !== 'demo_active'"
    class="mb-(--liwan-gap-card)"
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

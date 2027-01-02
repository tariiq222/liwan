<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import { ruleReplyPreview, weekSummary } from '@/composables/inbox/inboxAutomation'
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxChannelAutomation, useInboxWorkingHours } from '@/composables/inbox/useInboxAutomation'

// The working hours with the automatic messages they decide between, each with the condition the engine sends it under
// (`models/automation.py`). Which of the two are drawn is the unit's; a user who may not read them sees them locked.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; channelId: number | null; lit: readonly string[]; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const hours = useInboxWorkingHours()
const PARTS = ['welcome', 'away'] as const
const parts = computed(() => PARTS.filter(part => props.unit.stops.includes(part) || props.unit.lockedStops.includes(part)))
const locked = (part: string) => props.unit.lockedStops.includes(part)
const automation = useInboxChannelAutomation(() => (PARTS.some(part => props.unit.stops.includes(part)) ? props.channelId : null))

const day = (weekday: number) => t(`inbox.automation.hours.weekdays.${weekday}`)
const week = computed(() => hours.data.value && weekSummary(hours.data.value).map(({ from, to, ranges }) => ({
  days: from === to ? day(from) : `${day(from)} – ${day(to)}`,
  ranges,
})))

function condition(part: typeof PARTS[number]) {
  const stored = automation.data.value
  if (!stored) return ''
  if (part === 'away') return t('inboxBoard.hours.away', { hours: stored.away.repeat_hours })
  const days = stored.welcome.idle_days
  return days ? t('inboxBoard.hours.welcome.returning', { days }) : t('inboxBoard.hours.welcome.new')
}
function preview(part: typeof PARTS[number]) {
  const content = automation.data.value?.[part].content
  return content ? ruleReplyPreview(content).text : ''
}
</script>

<template>
  <div class="flex w-72 flex-col gap-3" data-testid="inbox-board-hours">
    <div v-bind="props.stop('hours')" class="flex flex-col gap-1">
      <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-hours-title" />
      <p v-if="hours.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
      <p v-else-if="week && !week.length" class="text-xs text-highlighted">{{ t('inbox.automation.hours.alwaysOpen') }}</p>
      <ul v-else-if="week" class="flex flex-col gap-0.5 text-xs text-highlighted">
        <li v-for="line in week" :key="line.days" class="flex flex-wrap justify-between gap-x-3">
          <span>{{ line.days }}</span>
          <span class="flex flex-wrap gap-x-2"><bdi v-for="range in line.ranges" :key="range" dir="ltr">{{ range }}</bdi></span>
        </li>
      </ul>
    </div>
    <div
      v-for="part in parts"
      :key="part"
      v-bind="locked(part) ? {} : props.stop(part)"
      class="flex flex-col gap-1.5 rounded-control border p-3"
      :class="props.lit.includes(part) ? 'border-primary bg-primary/10' : 'border-default'"
      :data-lit="props.lit.includes(part)"
      :data-testid="`inbox-board-${part}`"
    >
      <div class="flex items-center justify-between gap-2">
        <p class="text-xs font-medium text-muted">{{ t(`inbox.automation.${part}.title`) }}</p>
        <UIcon v-if="locked(part)" name="i-lucide-lock" class="size-3.5 text-muted" aria-hidden="true" />
        <UBadge v-else-if="automation.data.value" :color="automation.data.value[part].enabled ? 'primary' : 'neutral'" variant="subtle" size="sm">
          {{ t(automation.data.value[part].enabled ? 'inboxBoard.hours.on' : 'inboxBoard.hours.off') }}
        </UBadge>
      </div>
      <p v-if="locked(part)" class="text-xs text-muted">{{ t('inboxBoard.locked') }}</p>
      <template v-else>
        <p v-if="automation.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
        <p class="text-xs wrap-anywhere text-muted">{{ condition(part) }}</p>
        <p v-if="preview(part)" class="line-clamp-2 text-sm wrap-anywhere text-highlighted">{{ preview(part) }}</p>
      </template>
    </div>
  </div>
</template>

<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxSettings } from '@/composables/inbox/useInboxSettings'

// The first-reply alert and how long the customer waits for it.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const settings = useInboxSettings()
const value = computed(() => settings.data.value?.first_response_alert_minutes)
</script>

<template>
  <div v-bind="props.stop('alert')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-alert">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-alert-title" />
    <p v-if="settings.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
    <p v-else-if="value !== undefined" class="text-sm text-highlighted">{{ value ? t('inboxBoard.alert.after', { value }) : t('inboxBoard.alert.off') }}</p>
  </div>
</template>

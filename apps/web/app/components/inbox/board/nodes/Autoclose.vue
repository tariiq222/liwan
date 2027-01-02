<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxSettings } from '@/composables/inbox/useInboxSettings'

// When an idle conversation closes.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const settings = useInboxSettings()
const value = computed(() => settings.data.value?.auto_close_hours)
</script>

<template>
  <div v-bind="props.stop('autoclose')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-autoclose">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-autoclose-title" />
    <p v-if="settings.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
    <p v-else-if="value !== undefined" class="text-sm text-highlighted">{{ value ? t('inboxBoard.autoclose.after', { value }) : t('inboxBoard.autoclose.never') }}</p>
  </div>
</template>

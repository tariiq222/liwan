<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import type { InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxSharedBox } from '@/composables/inbox/inboxFeatures'
import { useInboxSettings } from '@/composables/inbox/useInboxSettings'

// Who gets a conversation that nobody took, and what happens to those of an agent who leaves (a team setting, so not said
// in the shared box).
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; stop: (id: string) => Record<string, unknown> }>()
const { t } = useI18n()
const settings = useInboxSettings()
const shared = useInboxSharedBox()
</script>

<template>
  <div v-bind="props.stop('distribution')" class="flex w-72 flex-col gap-2" data-testid="inbox-board-distribution">
    <InboxBoardNodeTitle :unit="{ ...props.unit, stops: [] }" :stop="props.stop" data-testid="inbox-board-distribution-title" />
    <p v-if="settings.error.value" class="text-xs text-error" role="alert">{{ t('errors.generic') }}</p>
    <template v-else-if="settings.data.value">
      <p class="text-sm text-highlighted">{{ t(`inboxBoard.distribution.assignment.${settings.data.value.assignment_policy}`) }}</p>
      <p v-if="!shared" class="text-xs text-muted">{{ t('inboxBoard.distribution.releaseLabel') }}: {{ t(`inboxBoard.distribution.release.${settings.data.value.unavailable_release}`) }}</p>
    </template>
  </div>
</template>

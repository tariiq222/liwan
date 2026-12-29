<script setup lang="ts">
import InboxBoardNumberSetting from '@/components/inbox/board/InboxBoardNumberSetting.vue'

// How long a customer may wait for the first reply before the assignee is told.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
</script>

<template>
  <InboxBoardNumberSetting
    field="first_response_alert_minutes"
    :max="1440"
    :title="t('inboxBoard.units.alert.title')"
    :label="t('inboxBoard.alert.label')"
    :hint="t('inboxBoard.alert.hint')"
    test-id="inbox-alert-minutes"
    :readonly="props.readonly"
    @update:dirty="emit('update:dirty', $event)"
    @close="emit('close')"
  />
</template>

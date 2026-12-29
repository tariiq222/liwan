<script setup lang="ts">
import InboxBoardNumberSetting from '@/components/inbox/board/InboxBoardNumberSetting.vue'

// How long a conversation may stay idle before it closes by itself.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ readonly: boolean }>()
const emit = defineEmits<{ 'update:dirty': [dirty: boolean]; 'close': [] }>()
const { t } = useI18n()
</script>

<template>
  <InboxBoardNumberSetting
    field="auto_close_hours"
    :max="720"
    :title="t('inboxBoard.units.autoclose.title')"
    :label="t('inboxBoard.autoclose.label')"
    :hint="t('inboxBoard.autoclose.hint')"
    test-id="inbox-autoclose-hours"
    :readonly="props.readonly"
    @update:dirty="emit('update:dirty', $event)"
    @close="emit('close')"
  />
</template>

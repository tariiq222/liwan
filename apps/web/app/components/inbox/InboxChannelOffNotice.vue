<script setup lang="ts">
import type { InboxChannelKind } from '@liwan/contracts'
import { channelKindLabelKey } from '@/composables/inbox/inboxChannelKind'
import { useInboxChannelKindOff } from '@/composables/inbox/inboxFeatures'

// Says why a screen offers nothing outward: the module of this channel kind is switched off. It draws nothing otherwise.
const props = defineProps<{ kind: InboxChannelKind; description?: string }>()
const { t } = useI18n()
const off = useInboxChannelKindOff(() => props.kind)
</script>

<template>
  <UAlert v-if="off" role="status" color="neutral" variant="subtle" icon="i-lucide-circle-pause" data-testid="inbox-channel-off" :title="t('inbox.channelOff.title', { kind: t(channelKindLabelKey(props.kind)) })" :description="props.description" />
</template>

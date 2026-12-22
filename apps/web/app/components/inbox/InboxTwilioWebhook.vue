<script setup lang="ts">
import { useClipboard } from '@vueuse/core'

const props = defineProps<{ url: string | null }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { copy, copied } = useClipboard({ copiedDuring: 2000 })

async function copyUrl() {
  if (!props.url) return
  try {
    await copy(props.url)
  } catch {
    toast.add({ title: t('errors.generic'), color: 'error' })
  }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('inbox.settings.channels.twilio.webhookTitle')" :description="url ? t('inbox.settings.channels.twilio.webhookHint') : undefined" data-testid="inbox-twilio-webhook">
    <div v-if="url" class="flex flex-wrap items-center gap-2">
      <code dir="ltr" class="min-w-0 break-all text-sm">{{ url }}</code>
      <UButton
        type="button" color="neutral" variant="ghost" size="sm" :disabled="!hydrated"
        :icon="copied ? 'i-lucide-check' : 'i-lucide-copy'"
        :label="t(copied ? 'inbox.health.webhook.copied' : 'inbox.health.webhook.copy')"
        @click="copyUrl"
      />
    </div>
    <p v-else class="text-sm text-muted">{{ t('inbox.settings.channels.twilio.webhookUnavailable') }}</p>
  </SharedRecordSection>
</template>

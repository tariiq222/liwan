<script setup lang="ts">
// The one-time value of a key or an endpoint secret, after create or rotate. The value lives in the caller's component state only: this
// component keeps it in nothing else, writes it to no store, address, storage or log, and the copy button is the only
// place it leaves.
defineProps<{ value: string; title: string; warning?: string }>()
const emit = defineEmits<{ done: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const clipboard = useClipboard({ copiedDuring: 2000 })

async function copy(value: string) {
  await clipboard.copy(value)
  toast.add({ title: t('integrations.keys.reveal.copied'), color: 'success' })
}
</script>

<template>
  <UAlert role="status" color="warning" variant="subtle" icon="i-lucide-key-round" :title="title" :description="warning ?? t('integrations.keys.reveal.warning')" data-testid="integration-key-reveal">
    <template #actions>
      <div class="flex w-full min-w-0 flex-wrap items-center gap-2">
        <code class="min-w-0 flex-1 break-all rounded-inner bg-elevated px-2 py-1 text-sm" dir="ltr" data-testid="integration-key-value">{{ value }}</code>
        <UButton color="neutral" variant="outline" icon="i-lucide-copy" :disabled="!hydrated" :label="t('integrations.keys.reveal.copy')" data-testid="integration-key-copy" @click="copy(value)" />
        <UButton color="primary" :label="t('integrations.keys.reveal.done')" data-testid="integration-key-done" @click="emit('done')" />
      </div>
    </template>
  </UAlert>
</template>

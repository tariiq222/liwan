<script setup lang="ts">
// The prompt box (no rest-state shadow): the field, then a toolbar row with the default slot (context pill or mode toggle)
// at inline-start and the send/stop button at inline-end. Enter sends, Shift+Enter inserts a newline; the full prompt has
// two rows, while `compact` (the side panel and an open conversation) is one row. The quiet notice below reminds users not
// to type sensitive data unless `hideNotice` is set (spec 2026-11-04 §6.12).
const props = defineProps<{
  disabled: boolean
  pending: boolean
  compact?: boolean
  stoppable?: boolean
  hideNotice?: boolean
}>()
const emit = defineEmits<{ send: [text: string]; stop: [] }>()
const { t } = useI18n()
const text = defineModel<string>({ default: '' })
const noticeId = useId()
const blocked = computed(() => props.disabled || props.pending)
const canSend = computed(() => !blocked.value && text.value.trim().length > 0)

function submit() {
  if (!canSend.value) return
  const payload = text.value.trim()
  text.value = ''
  emit('send', payload)
}

// An IME composition's Enter only confirms the composition.
function onKeydown(event: KeyboardEvent) {
  if (event.key !== 'Enter' || event.shiftKey || event.isComposing) return
  event.preventDefault()
  submit()
}
</script>

<template>
  <div class="grid gap-1.5">
    <form
      class="flex flex-col gap-3 border border-default bg-muted/60 transition-colors focus-within:border-(--primary-solid) focus-within:bg-default"
      :class="props.compact ? 'rounded-card p-3' : 'rounded-surface p-4'"
      @submit.prevent="submit"
    >
      <UTextarea
        v-model="text"
        class="min-w-0 flex-1"
        variant="none"
        :rows="props.compact ? 1 : 2"
        autoresize
        :maxrows="8"
        :disabled="blocked"
        :placeholder="t('ai.composer.placeholder')"
        :aria-label="t('ai.composer.placeholder')"
        :aria-describedby="props.hideNotice ? undefined : noticeId"
        :ui="{ base: props.compact ? 'w-full resize-none px-1 py-1' : 'w-full resize-none px-1 py-1 text-(length:--liwan-fs-conversation-title)' }"
        data-testid="ai-composer"
        @keydown="onKeydown"
      />
      <div class="flex flex-wrap items-center gap-2">
        <slot />
        <UButton
          v-if="props.pending && props.stoppable"
          type="button"
          color="neutral"
          variant="outline"
          class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11 ms-auto shrink-0"
          icon="i-lucide-square"
          :size="props.compact ? 'md' : 'lg'"
          :label="props.compact ? undefined : t('ai.composer.stop')"
          :aria-label="t('ai.composer.stop')"
          data-testid="ai-stop"
          @click="emit('stop')"
        />
        <UButton
          v-else
          type="submit"
          class="liwan-touch-target pointer-coarse:min-h-11 pointer-coarse:min-w-11 ms-auto shrink-0"
          icon="i-lucide-send"
          :ui="{ leadingIcon: 'rtl:rotate-180' }"
          :size="props.compact ? 'md' : 'lg'"
          :label="props.compact ? undefined : t(props.pending ? 'ai.composer.sending' : 'ai.composer.send')"
          :disabled="!canSend"
          :loading="props.pending"
          :aria-label="t(props.pending ? 'ai.composer.sending' : 'ai.composer.send')"
          data-testid="ai-send"
        />
      </div>
    </form>
    <p v-if="!props.hideNotice" :id="noticeId" class="px-1 text-center text-xs text-muted" data-testid="ai-composer-notice">{{ t('ai.composer.notice') }}</p>
  </div>
</template>

<script setup lang="ts">
// The frame of every settings panel on the board: its title, the fields, and an explicit Save and Cancel. A readonly panel
// has neither. The panel owns the draft; what Cancel drops and what Save sends are its business.
const props = withDefaults(defineProps<{
  title: string
  readonly?: boolean
  dirty?: boolean
  pending?: boolean
  /** The draft is complete enough for the server. */
  canSave?: boolean
}>(), { canSave: true })
const emit = defineEmits<{ save: []; cancel: []; close: [] }>()
defineSlots<{ 'default'?: () => unknown; 'header'?: () => unknown; 'footer-start'?: () => unknown }>()
const { t } = useI18n()
const hydrated = useHydrated()
const savable = computed(() => hydrated.value && props.dirty && props.canSave && !props.pending)
const submit = () => { if (savable.value) emit('save') }
</script>

<template>
  <form class="flex min-h-full flex-col gap-4" method="post" novalidate data-testid="inbox-board-panel" @submit.prevent="submit">
    <header class="flex flex-col gap-3">
      <div class="flex items-start justify-between gap-3">
        <h2 class="min-w-0 text-sm font-semibold wrap-anywhere text-highlighted">{{ props.title }}</h2>
        <UButton type="button" color="neutral" variant="ghost" size="sm" square icon="i-lucide-x" :disabled="!hydrated" :aria-label="t('app.close')" data-testid="inbox-board-panel-close" @click="emit('close')" />
      </div>
      <slot name="header" />
    </header>
    <div class="flex flex-1 flex-col gap-4"><slot /></div>
    <footer v-if="!props.readonly" class="flex flex-wrap items-center gap-2">
      <slot name="footer-start" />
      <div class="ms-auto flex items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :disabled="!hydrated || props.pending" :label="t('app.cancel')" data-testid="inbox-board-panel-cancel" @click="emit('cancel')" />
        <UButton type="submit" :disabled="!savable" :loading="props.pending" :label="t('app.save')" data-testid="inbox-board-panel-save" />
      </div>
    </footer>
  </form>
</template>

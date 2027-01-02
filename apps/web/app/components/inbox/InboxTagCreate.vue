<script setup lang="ts">
import type { InboxTag } from '@liwan/contracts'
import { useSaveInboxTag } from '@/composables/inbox/useInboxSettings'
import { saveErrorMessage } from '@/utils/formFeedback'

// Adds a tag by its name: the last line of the tags section, and beside the tags of a rule. It may stand inside another
// form, so Enter adds the tag and never submits that one. The caller draws it for a holder of `inbox.settings.manage` only.
const props = defineProps<{ disabled?: boolean; placeholder: string }>()
/** A tag is being added, for a caller that locks its own controls meanwhile. */
const pending = defineModel<boolean>('pending', { default: false })
const emit = defineEmits<{ created: [tag: InboxTag] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save } = useSaveInboxTag()
const name = ref('')
const errorMessage = ref('')
const locked = computed(() => !hydrated.value || props.disabled || pending.value)

async function create() {
  const wanted = name.value.trim()
  if (locked.value || !wanted) return
  errorMessage.value = ''
  pending.value = true
  try {
    emit('created', await save({ body: { name: wanted } }))
    name.value = ''
  } catch (e) {
    errorMessage.value = saveErrorMessage(e, t('errors.generic'), t('errors.saveUncertain'))
  } finally {
    pending.value = false
  }
}

function onEnter(event: KeyboardEvent) {
  // The Enter that ends an input method's composition is part of the name.
  if (event.isComposing) return
  event.preventDefault()
  void create()
}
</script>

<template>
  <div class="flex flex-col gap-1.5">
    <div class="flex flex-wrap items-center gap-2">
      <UInput v-model="name" class="min-w-40 flex-1" :placeholder="props.placeholder" :aria-label="props.placeholder" :maxlength="64" :disabled="locked" data-testid="inbox-tag-name" @keydown.enter="onEnter" />
      <UButton type="button" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('app.list.add')" :loading="pending" :disabled="locked || !name.trim()" data-testid="inbox-tag-add" @click="create" />
    </div>
    <p v-if="errorMessage" class="text-sm text-error" role="alert">{{ errorMessage }}</p>
  </div>
</template>

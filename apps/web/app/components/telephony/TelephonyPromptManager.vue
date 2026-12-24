<script setup lang="ts">
import { computed, onBeforeUnmount, ref, watch } from 'vue'
import { TelephonyPromptSchema, TelephonyPromptPreviewSchema, TelephonyPromptDeleteSchema, type TelephonyIvrConfig, type TelephonyPrompt } from '@liwan/contracts'
import { promptReferences, validatePromptFile } from '../../composables/telephony/ivrRouting'
import { ApiError } from '../../composables/useApi'

const props = defineProps<{ prompts: TelephonyPrompt[]; configs: TelephonyIvrConfig[]; disabled: boolean; readonly?: boolean }>()
const emit = defineEmits<{ changed: [] }>()
const { t } = useI18n()
const { $api } = useApi()
const hydrated = useHydrated()
const name = ref('')
const file = ref<File | null>(null)
const fileInput = ref<{ inputRef?: HTMLInputElement } | null>(null)
const busy = ref(false)
const error = ref('')
const preview = ref<{ id: number; src: string } | null>(null)
const previewLoading = ref<number | null>(null)
const deleting = ref<number | null>(null)
const locked = computed(() => props.disabled || !hydrated.value || busy.value)
const references = (id: number) => promptReferences(id, props.configs)
const inUse = (id: number) => references(id).length > 0
let previewRequest = 0
function clearPreview() {
  previewRequest += 1
  preview.value = null
  previewLoading.value = null
}
onBeforeUnmount(clearPreview)
watch(() => props.prompts, items => {
  const id = preview.value?.id ?? previewLoading.value
  if (id != null && !items.some(prompt => prompt.id === id)) clearPreview()
})
function chooseFile(event: Event) {
  file.value = null
  error.value = ''
  const chosen = (event.target as HTMLInputElement).files?.[0]
  if (!chosen) return
  const invalid = validatePromptFile(chosen)
  if (invalid) { error.value = t(`telephony.ivr.prompts.${invalid}Error`); return }
  file.value = chosen
  if (!name.value.trim()) name.value = chosen.name.replace(/\.(wav|mp3)$/i, '').slice(0, 80)
}
function selectFile() { if (!locked.value) fileInput.value?.inputRef?.click() }
async function upload() {
  if (locked.value || !file.value || !name.value.trim() || name.value.trim().length > 80) return
  busy.value = true; error.value = ''
  try {
    const bytes = new Uint8Array(await file.value.arrayBuffer())
    let binary = ''
    for (const byte of bytes) binary += String.fromCharCode(byte)
    await $api('/api/v1/telephony/prompts', { method: 'POST', body: { name: name.value.trim(), filename: file.value.name, contentBase64: btoa(binary) }, schema: TelephonyPromptSchema })
    file.value = null; name.value = ''
    if (fileInput.value?.inputRef) fileInput.value.inputRef.value = ''
    emit('changed')
  } catch (failure) { error.value = failure instanceof ApiError ? failure.message : t('errors.generic') }
  finally { busy.value = false }
}
/** Listening is a read, so a locked or read-only workspace still plays a recording. */
async function listen(id: number) {
  if (!hydrated.value || busy.value) return
  const request = ++previewRequest
  preview.value = null; previewLoading.value = id; error.value = ''
  try {
    const result = await $api(`/api/v1/telephony/prompts/${id}/preview`, { schema: TelephonyPromptPreviewSchema })
    if (request === previewRequest) preview.value = { id, src: `data:audio/wav;base64,${result.contentBase64}` }
  } catch (failure) { if (request === previewRequest) error.value = failure instanceof ApiError ? failure.message : t('errors.generic') }
  finally { if (request === previewRequest) previewLoading.value = null }
}
async function remove() {
  const id = deleting.value
  if (locked.value || id === null || inUse(id)) return
  busy.value = true; error.value = ''
  try {
    await $api(`/api/v1/telephony/prompts/${id}`, { method: 'DELETE', schema: TelephonyPromptDeleteSchema })
    if (preview.value?.id === id || previewLoading.value === id) clearPreview()
    emit('changed')
  } catch (failure) { error.value = failure instanceof ApiError ? failure.message : t('errors.generic') }
  finally { busy.value = false; deleting.value = null }
}
defineExpose({ listen })
</script>

<template>
  <SharedRecordSection id="prompts" variant="panel" :title="t('telephony.ivr.prompts.title')" :description="t('telephony.ivr.prompts.hint')">
    <div class="grid gap-(--liwan-gap-card)">
      <UAlert v-if="error" role="alert" color="error" variant="subtle" :description="error" />
      <div class="grid items-start gap-(--liwan-gap-card) lg:grid-cols-3">
      <SharedSubCard v-if="!readonly" class="grid gap-(--liwan-gap-card)">
        <h3 class="text-sm font-semibold">{{ t('telephony.ivr.prompts.addRecording') }}</h3>
        <UFormField name="prompt-name" :label="t('telephony.ivr.prompts.name')"><UInput v-model="name" class="w-full" :maxlength="80" :disabled="locked" data-testid="prompt-name" /></UFormField>
        <UFormField name="prompt-file" :label="t('telephony.ivr.prompts.file')">
          <UInput ref="fileInput" type="file" accept=".wav,.mp3,audio/wav,audio/mpeg" class="sr-only" tabindex="-1" :disabled="locked" data-testid="prompt-file" @change="chooseFile" />
          <div class="grid gap-2"><UButton type="button" color="neutral" variant="outline" icon="i-lucide-folder-open" :label="t('telephony.ivr.prompts.chooseFile')" :disabled="locked" data-testid="prompt-choose-file" @click="selectFile" /><bdi class="block min-w-0 truncate text-xs text-muted" :title="file?.name">{{ file?.name ?? t('telephony.ivr.prompts.noFile') }}</bdi></div>
        </UFormField>
        <UButton type="button" icon="i-lucide-upload" :label="t('telephony.ivr.prompts.upload')" :loading="busy" :disabled="locked || !file || !name.trim()" data-testid="prompt-upload" @click="upload" />
      </SharedSubCard>
      <div class="grid min-w-0 gap-(--liwan-gap-card)" :class="readonly ? 'lg:col-span-3' : 'lg:col-span-2'">
      <h3 class="text-sm font-semibold">{{ t('telephony.ivr.prompts.readyLibrary') }}</h3>
      <SharedEmptyState v-if="!prompts.length" :title="t('telephony.ivr.prompts.empty')" icon="i-lucide-audio-lines" />
      <SharedSubCard v-for="prompt in prompts" :key="prompt.id">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <div class="min-w-0"><p class="text-sm font-medium">{{ prompt.name }}</p><p class="text-xs text-muted">{{ t('telephony.ivr.prompts.ready', { seconds: Math.ceil(prompt.durationMs / 1000) }) }}</p></div>
          <div class="flex flex-wrap gap-2">
            <UButton type="button" color="neutral" variant="outline" icon="i-lucide-play" :label="t('telephony.ivr.prompts.listen')" :loading="previewLoading === prompt.id" :disabled="!hydrated || busy" :data-testid="`prompt-preview-${prompt.id}`" @click="listen(prompt.id)" />
            <UButton v-if="!readonly" type="button" color="error" variant="ghost" icon="i-lucide-trash-2" :label="t('telephony.ivr.prompts.delete')" :disabled="locked || inUse(prompt.id)" :data-testid="`prompt-delete-${prompt.id}`" @click="deleting = prompt.id" />
          </div>
        </div>
        <div v-if="inUse(prompt.id)" class="mt-2 text-xs text-muted">
          <p>{{ t('telephony.ivr.prompts.inUse') }}</p>
          <ul class="list-inside list-disc"><li v-for="reference in references(prompt.id)" :key="reference">{{ reference === 'closed' ? t('telephony.ivr.closedPrompt') : reference }}</li></ul>
        </div>
        <audio v-if="preview?.id === prompt.id" :src="preview.src" controls preload="none" class="mt-2 w-full" :aria-label="t('telephony.ivr.prompts.preview', { name: prompt.name })" data-testid="prompt-audio" @error="error = t('telephony.ivr.prompts.playbackError')" />
      </SharedSubCard>
      </div>
      </div>
      <SharedInlineConfirm v-if="deleting !== null" :title="t('telephony.ivr.prompts.deleteTitle')" :description="t('telephony.ivr.prompts.deleteHint')" :confirm-label="t('telephony.ivr.prompts.delete')" :pending="busy" @confirm="remove" @cancel="deleting = null" />
    </div>
  </SharedRecordSection>
</template>

<script setup lang="ts">
import { IMAGE_UPLOAD_LIMITS, type ImageUpload } from '@liwan/contracts'
import { IMAGE_ACCEPT, imageBody, imageProblem, type ImageChange, type ImageProblem } from '@/composables/imageUpload'

// The picture of a record (a product's image, a customer's logo): choose a JPEG or PNG, see the new file before saving, or remove the stored one. The API never
// returns the stored file, so a record that already has an image shows only that it has one. The form sends the image
// only when it changed (`modelValue` is not `keep`). The caller names its own words with `keys`, the locale
// namespace that holds the `label`, `hint`, `choose`... entries.
const props = withDefaults(defineProps<{ modelValue: ImageChange; stored: boolean; disabled?: boolean; error?: string; keys: string }>(), {})
const emit = defineEmits<{ 'update:modelValue': [value: ImageChange] }>()
const { t, n } = useI18n()
const { me } = useMe()
const demo = computed(() => me.value?.platform?.is_demo === true)
const picker = ref<{ reset: () => void } | null>(null)
const problem = ref<ImageProblem | 'unreadable' | null>(null)
const preview = ref<string | null>(null)
const fileName = ref('')

function dropPreview() {
  if (preview.value) URL.revokeObjectURL(preview.value)
  preview.value = null
}
watch(() => props.modelValue.kind, (kind) => { if (kind !== 'set') dropPreview() })
onBeforeUnmount(dropPreview)

// Each choice is read on its own turn: a file still being read when the user picks another is dropped.
let turn = 0
async function choose(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  if (demo.value || !file) return
  problem.value = imageProblem(file)
  if (problem.value) { picker.value?.reset(); return }
  const mine = ++turn
  let image: ImageUpload
  try {
    image = await imageBody(file)
  } catch {
    // The browser could not read the file (it was moved or deleted after it was chosen): nothing is chosen.
    if (mine === turn) { problem.value = 'unreadable'; picker.value?.reset() }
    return
  }
  if (mine !== turn) return
  dropPreview()
  preview.value = URL.createObjectURL(file)
  fileName.value = file.name
  emit('update:modelValue', { kind: 'set', image })
}
function setChange(change: ImageChange) {
  if (demo.value) return
  turn += 1
  problem.value = null
  picker.value?.reset()
  emit('update:modelValue', change)
}

const status = computed(() => {
  if (props.modelValue.kind === 'set') return t(`${props.keys}.chosen`, { name: fileName.value })
  if (props.modelValue.kind === 'remove') return t(`${props.keys}.willRemove`)
  return t(props.stored ? `${props.keys}.stored` : `${props.keys}.none`)
})
const problemText = computed(() => {
  if (problem.value === 'type') return t(`${props.keys}.badType`)
  if (problem.value === 'empty') return t(`${props.keys}.empty`)
  if (problem.value === 'tooLarge') return t(`${props.keys}.tooLarge`, { size: n(IMAGE_UPLOAD_LIMITS.bytes / (1024 * 1024)) })
  if (problem.value === 'unreadable') return t(`${props.keys}.unreadable`)
  return props.error
})
</script>

<template>
  <UFormField :label="t(`${props.keys}.label`)" name="image" :error="problemText" :help="t(`${props.keys}.hint`, { size: n(IMAGE_UPLOAD_LIMITS.bytes / (1024 * 1024)) })">
    <div class="flex flex-wrap items-center gap-3">
      <img v-if="preview" :src="preview" :alt="t(`${props.keys}.previewAlt`)" class="size-16 rounded-control object-cover ring ring-default" data-testid="image-upload-preview">
      <span class="min-w-0 text-sm text-muted" data-testid="image-upload-status">{{ status }}</span>
      <SharedFileField v-if="!demo" ref="picker" :accept="IMAGE_ACCEPT" :label="t(`${props.keys}.choose`)" :show-file-name="false" :disabled="props.disabled" data-testid="image-upload-file" @change="choose" />
      <UButton v-if="!demo && props.modelValue.kind !== 'keep'" type="button" color="neutral" variant="ghost" icon="i-lucide-undo-2" :disabled="props.disabled" :label="t(props.modelValue.kind === 'set' ? `${props.keys}.discard` : `${props.keys}.keep`)" data-testid="image-upload-undo" @click="setChange({ kind: 'keep' })" />
      <UButton v-else-if="!demo && props.stored" type="button" color="neutral" variant="ghost" icon="i-lucide-trash-2" :disabled="props.disabled" :label="t(`${props.keys}.remove`)" data-testid="image-upload-remove" @click="setChange({ kind: 'remove' })" />
    </div>
    <p v-if="demo" class="text-xs text-muted">{{ t('errors.codes.demo_upload_disabled') }}</p>
  </UFormField>
</template>

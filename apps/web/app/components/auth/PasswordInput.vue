<script setup lang="ts">
// Password input with an accessible show/hide toggle shared by standalone auth and account-link pages.
// Wrapped in an explicit `dir="ltr"` container so `#trailing` and Nuxt UI's logical `pe-*` padding always sit
// on the end of the LTR password text in both RTL (Arabic) and LTR (English) documents without overlap.
const model = defineModel<string>({ default: '' })

const props = withDefaults(defineProps<{
  id?: string
  autocomplete?: string
  disabled?: boolean
  required?: boolean
  maxlength?: number | string
  autofocus?: boolean
  placeholder?: string
}>(), {
  autocomplete: 'current-password',
  disabled: false,
  required: false,
  autofocus: false,
})

const emit = defineEmits<{ blur: [event: FocusEvent] }>()

const { t } = useI18n()
const hydrated = useHydrated()
const revealed = ref(false)
</script>

<template>
  <div dir="ltr" class="w-full">
    <UInput
      :id="props.id"
      v-model="model"
      :type="revealed ? 'text' : 'password'"
      :autocomplete="props.autocomplete"
      :disabled="props.disabled"
      :required="props.required"
      :maxlength="props.maxlength"
      :autofocus="props.autofocus"
      :placeholder="props.placeholder"
      dir="ltr"
      size="xl"
      class="w-full text-start"
      :ui="{ trailing: 'pe-1' }"
      @blur="emit('blur', $event)"
    >
      <template #trailing>
        <UButton
          type="button"
          color="neutral"
          variant="ghost"
          size="sm"
          square
          :ui="{ leadingIcon: 'size-4' }"
          :icon="revealed ? 'i-lucide-eye-off' : 'i-lucide-eye'"
          :aria-pressed="revealed"
          :disabled="!hydrated || props.disabled"
          class="pointer-coarse:min-h-11 pointer-coarse:min-w-11"
          @click="revealed = !revealed"
        >
          <span class="sr-only">{{ revealed ? t('auth.hidePassword') : t('auth.showPassword') }}</span>
        </UButton>
      </template>
    </UInput>
  </div>
</template>

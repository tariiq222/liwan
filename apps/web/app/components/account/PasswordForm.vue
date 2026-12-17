<script setup lang="ts">
import { PasswordChangeSchema } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { clearPasswordRefs, passwordErrorField, validatePasswordForm } from '@/composables/passwordForm'
import { useChangePassword } from '@/composables/useChangePassword'

const { t } = useI18n()
const hydrated = useHydrated()
const mutation = useChangePassword()
const toast = useToast()

const current = ref('')
const next = ref('')
const confirm = ref('')
const currentError = ref<string | null>(null)
const newError = ref<string | null>(null)
const confirmError = ref<string | null>(null)
const formError = ref<string | null>(null)
const success = ref(false)
const fields = { current, next, confirm }

const pending = computed(() => mutation.isPending.value)
const disabled = computed(() => !hydrated.value || pending.value)

// A new key remounts the three inputs, so a revealed password is hidden again together with its cleared value.
const fieldsKey = ref(0)
function clearSecrets() {
  clearPasswordRefs(fields)
  fieldsKey.value += 1
}

function clearMessages() {
  currentError.value = null
  newError.value = null
  confirmError.value = null
  formError.value = null
  success.value = false
}

async function focusFirstError() {
  await nextTick()
  if (typeof document === 'undefined') return
  const targetId = currentError.value ? 'pw-current' : newError.value ? 'pw-new' : confirmError.value ? 'pw-confirm' : null
  if (targetId) document.getElementById(targetId)?.focus()
}

async function submit() {
  clearMessages()
  const validation = validatePasswordForm(current.value, next.value, confirm.value)
  if (!current.value) currentError.value = t('account.currentRequired')
  if (validation.weak) newError.value = t('account.passwordTooShort')
  if (validation.mismatch) confirmError.value = t('account.passwordMismatch')
  if (!validation.valid) {
    await focusFirstError()
    return
  }

  try {
    const payload = PasswordChangeSchema.parse({ current: current.value, new: next.value })
    await mutation.mutateAsync(payload)
    clearSecrets()
    await refreshNuxtData('me')
    success.value = true
    toast.add({ title: t('account.success'), color: 'success' })
  } catch (error) {
    const apiError = error instanceof ApiError ? error : null
    const field = apiError ? passwordErrorField(apiError.code) : null
    if (field === 'current') currentError.value = apiError!.message
    else if (field === 'new') newError.value = apiError!.message
    else formError.value = apiError?.message ?? t('errors.generic')
    await focusFirstError()
  } finally {
    mutation.reset()
  }
}

onBeforeUnmount(() => {
  clearSecrets()
  mutation.reset()
})
</script>

<template>
  <UForm :state="{ current, next, confirm }" novalidate class="liwan-form" method="post" @submit="submit">
    <UAlert v-if="formError" role="alert" color="error" variant="subtle" :title="formError" data-testid="pw-form-error" />

    <div class="grid gap-(--liwan-gap-card) md:grid-cols-3" data-testid="pw-fields-grid">
      <UFormField :label="t('account.currentPassword')" name="pw-current" required :error="currentError ?? undefined">
        <AuthPasswordInput v-model="current" :key="`pw-current-${fieldsKey}`" id="pw-current" test-id="pw-current" autocomplete="current-password" size="md" :disabled="disabled" />
        <template v-if="currentError" #error><span role="alert">{{ currentError }}</span></template>
      </UFormField>

      <UFormField
        :label="t('account.newPassword')"
        name="pw-new"
        required
        :help="t('account.passwordTooShort')"
        :ui="{ help: 'text-xs text-toned' }"
        :error="newError ?? undefined"
      >
        <AuthPasswordInput v-model="next" :key="`pw-new-${fieldsKey}`" id="pw-new" test-id="pw-new" autocomplete="new-password" size="md" :disabled="disabled" />
        <template v-if="newError" #error><span role="alert">{{ newError }}</span></template>
      </UFormField>

      <UFormField :label="t('account.confirmPassword')" name="pw-confirm" required :error="confirmError ?? undefined">
        <AuthPasswordInput v-model="confirm" :key="`pw-confirm-${fieldsKey}`" id="pw-confirm" test-id="pw-confirm" autocomplete="new-password" size="md" :disabled="disabled" />
        <template v-if="confirmError" #error><span role="alert">{{ confirmError }}</span></template>
      </UFormField>
    </div>

    <UAlert v-if="success" role="status" color="success" variant="subtle" :title="t('account.success')" />
    <SharedFormActions>
      <UButton type="submit" data-testid="pw-submit" class="w-full sm:w-auto" :label="t('account.submit')" :loading="pending" :disabled="disabled" />
    </SharedFormActions>
  </UForm>
</template>

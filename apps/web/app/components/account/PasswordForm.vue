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
const showCurrent = ref(false)
const showNext = ref(false)
const showConfirm = ref(false)
const currentError = ref<string | null>(null)
const newError = ref<string | null>(null)
const confirmError = ref<string | null>(null)
const formError = ref<string | null>(null)
const success = ref(false)
const fields = { current, next, confirm }

const pending = computed(() => mutation.isPending.value)
const disabled = computed(() => !hydrated.value || pending.value)

function clearSecrets() {
  clearPasswordRefs(fields)
  showCurrent.value = false
  showNext.value = false
  showConfirm.value = false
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
        <div dir="ltr" class="w-full">
          <UInput
            id="pw-current" v-model="current" data-testid="pw-current" :type="showCurrent ? 'text' : 'password'"
            autocomplete="current-password" dir="ltr" class="w-full text-start"
            :ui="{ trailing: 'pe-1' }"
            :disabled="disabled"
          >
            <template #trailing>
              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                size="xs"
                square
                :ui="{ leadingIcon: 'size-4' }"
                :icon="showCurrent ? 'i-lucide-eye-off' : 'i-lucide-eye'"
                :aria-pressed="Boolean(showCurrent)"
                :aria-label="t(showCurrent ? 'auth.hidePassword' : 'auth.showPassword')"
                :disabled="disabled"
                class="size-8 justify-center pointer-coarse:min-h-11 pointer-coarse:min-w-11"
                data-testid="pw-current-toggle"
                @click="showCurrent = !showCurrent"
              />
            </template>
          </UInput>
        </div>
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
        <div dir="ltr" class="w-full">
          <UInput
            id="pw-new" v-model="next" data-testid="pw-new" :type="showNext ? 'text' : 'password'"
            autocomplete="new-password" dir="ltr" class="w-full text-start"
            :ui="{ trailing: 'pe-1' }"
            :disabled="disabled"
          >
            <template #trailing>
              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                size="xs"
                square
                :ui="{ leadingIcon: 'size-4' }"
                :icon="showNext ? 'i-lucide-eye-off' : 'i-lucide-eye'"
                :aria-pressed="Boolean(showNext)"
                :aria-label="t(showNext ? 'auth.hidePassword' : 'auth.showPassword')"
                :disabled="disabled"
                class="size-8 justify-center pointer-coarse:min-h-11 pointer-coarse:min-w-11"
                data-testid="pw-new-toggle"
                @click="showNext = !showNext"
              />
            </template>
          </UInput>
        </div>
        <template v-if="newError" #error><span role="alert">{{ newError }}</span></template>
      </UFormField>

      <UFormField :label="t('account.confirmPassword')" name="pw-confirm" required :error="confirmError ?? undefined">
        <div dir="ltr" class="w-full">
          <UInput
            id="pw-confirm" v-model="confirm" data-testid="pw-confirm" :type="showConfirm ? 'text' : 'password'"
            autocomplete="new-password" dir="ltr" class="w-full text-start"
            :ui="{ trailing: 'pe-1' }"
            :disabled="disabled"
          >
            <template #trailing>
              <UButton
                type="button"
                color="neutral"
                variant="ghost"
                size="xs"
                square
                :ui="{ leadingIcon: 'size-4' }"
                :icon="showConfirm ? 'i-lucide-eye-off' : 'i-lucide-eye'"
                :aria-pressed="Boolean(showConfirm)"
                :aria-label="t(showConfirm ? 'auth.hidePassword' : 'auth.showPassword')"
                :disabled="disabled"
                class="size-8 justify-center pointer-coarse:min-h-11 pointer-coarse:min-w-11"
                data-testid="pw-confirm-toggle"
                @click="showConfirm = !showConfirm"
              />
            </template>
          </UInput>
        </div>
        <template v-if="confirmError" #error><span role="alert">{{ confirmError }}</span></template>
      </UFormField>
    </div>

    <UAlert v-if="success" role="status" color="success" variant="subtle" :title="t('account.success')" />
    <SharedFormActions>
      <UButton type="submit" data-testid="pw-submit" class="w-full sm:w-auto" :label="t('account.submit')" :loading="pending" :disabled="disabled" />
    </SharedFormActions>
  </UForm>
</template>

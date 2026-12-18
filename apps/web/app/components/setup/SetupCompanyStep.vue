<script setup lang="ts">
import type { CompanyProfile, CompanyProfilePatch } from '@liwan/contracts'
import { avatarProps } from '@liwan/ui/app/utils/avatarTone'
import { ApiError } from '@/composables/useApi'
import { useCompanyProfile, useUpdateCompany, useUploadCompanyLogo } from '@/composables/useCompanyProfile'
import { saveErrorMessage } from '@/utils/formFeedback'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  navigate: []
}>()

const MAX_LOGO_BYTES = 2 * 1024 * 1024
const LOGO_TYPES = ['image/png', 'image/jpeg']

const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const formId = useId()
const canRead = computed(() => can('settings.company.read'))
const canManage = computed(() => can('settings.company.manage'))

const { data: profile, isLoading, error, refetch } = useCompanyProfile(canRead)
const update = useUpdateCompany()
const uploadLogo = useUploadCompanyLogo()

const name = ref('')
const reportHeader = ref('')
const companyRegistry = ref('')
const city = ref('')
const email = ref('')
const phone = ref('')
const initialized = ref(false)
const saveError = ref('')
const logoError = ref('')
const logoSaved = ref(false)
const logoInput = ref<{ reset: () => void } | null>(null)

function syncFromProfile(value: CompanyProfile) {
  name.value = value.name ?? ''
  reportHeader.value = value.report_header ?? ''
  companyRegistry.value = value.company_registry ?? ''
  city.value = value.address.city ?? ''
  email.value = value.email ?? ''
  phone.value = value.phone ?? ''
  initialized.value = true
}

watch(profile, (value) => {
  if (value && !initialized.value) syncFromProfile(value)
}, { immediate: true })

const logoAvatar = computed(() => {
  const current = profile.value
  if (!current) return {}
  return {
    ...avatarProps(current.name, current.id),
    ...(current.logo_url ? { src: current.logo_url } : {}),
  }
})

const locked = computed(() => !hydrated.value || !canManage.value || update.isPending.value || Boolean(props.busy))

function readFileBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => resolve(String(reader.result).split(',', 2)[1] ?? '')
    reader.onerror = () => reject(reader.error)
    reader.readAsDataURL(file)
  })
}

async function onLogoChange(event: Event) {
  const file = (event.target as HTMLInputElement).files?.[0]
  logoError.value = ''
  logoSaved.value = false
  if (!file) return
  if (!LOGO_TYPES.includes(file.type)) {
    logoError.value = t('settings.company.errors.logoFormat')
  } else if (file.size > MAX_LOGO_BYTES) {
    logoError.value = t('settings.company.errors.logoSize')
  } else {
    try {
      await uploadLogo.mutateAsync({ data: await readFileBase64(file) })
      logoSaved.value = true
    } catch (cause) {
      logoError.value = cause instanceof ApiError ? cause.message : t('settings.company.errors.logoRead')
    }
  }
  logoInput.value?.reset()
}

function buildPatch(current: CompanyProfile): CompanyProfilePatch {
  const patch: CompanyProfilePatch = {}
  const trimmedName = name.value.trim()
  if (trimmedName && trimmedName !== current.name) patch.name = trimmedName
  const norm = (val: string) => val.trim() || null
  if (norm(reportHeader.value) !== (current.report_header ?? null)) patch.report_header = norm(reportHeader.value)
  if (norm(companyRegistry.value) !== (current.company_registry ?? null)) patch.company_registry = norm(companyRegistry.value)
  if (norm(city.value) !== (current.address.city ?? null)) patch.city = norm(city.value)
  if (norm(email.value) !== (current.email ?? null)) patch.email = norm(email.value)
  if (norm(phone.value) !== (current.phone ?? null)) patch.phone = norm(phone.value)
  return patch
}

async function saveAndContinue() {
  saveError.value = ''
  if (!hydrated.value || update.isPending.value || props.busy) return
  if (!canManage.value || !profile.value) {
    emit('done')
    return
  }
  if (!name.value.trim()) {
    saveError.value = t('settings.company.errors.nameRequired')
    return
  }
  const patch = buildPatch(profile.value)
  if (Object.keys(patch).length > 0) {
    try {
      await update.mutateAsync(patch)
    } catch (cause) {
      saveError.value = saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
      return
    }
  }
  emit('done')
}
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-company">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.company.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.company.purpose') }}</p>
    </div>

    <UAlert
      v-if="!canRead"
      color="neutral"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('setup.notes.permission')"
      data-testid="setup-company-no-permission"
    />

    <SharedPageState v-else :loading="isLoading" :error="error" @retry="refetch()">
      <form v-if="profile" :id="formId" class="flex flex-col gap-5" @submit.prevent="saveAndContinue">
        <div class="flex flex-wrap items-center gap-4 rounded-card border border-default bg-elevated/40 p-4">
          <UAvatar v-bind="logoAvatar" size="xl" class="size-12 shrink-0" data-testid="setup-company-logo-preview" />
          <div class="min-w-0 flex-1 space-y-1">
            <p class="text-sm font-semibold text-highlighted">{{ t('settings.company.logo') }}</p>
            <p class="text-xs text-muted">{{ t('settings.company.logoHint') }}</p>
          </div>
          <SharedFileField
            ref="logoInput"
            accept="image/png,image/jpeg"
            :label="t('settings.company.logoChoose')"
            :show-file-name="false"
            :disabled="locked || uploadLogo.isPending.value"
            data-testid="setup-company-logo"
            @change="onLogoChange"
          />
        </div>

        <UAlert v-if="logoError" color="error" variant="subtle" role="alert" icon="i-lucide-circle-alert" :title="logoError" />
        <UAlert v-else-if="logoSaved" color="success" variant="subtle" role="status" icon="i-lucide-circle-check" :title="t('settings.company.logoSaved')" />

        <div class="liwan-auto-grid gap-(--liwan-gap-card)">
          <UFormField name="name" :label="t('settings.company.name')" required>
            <UInput v-model="name" required class="w-full" :disabled="locked" data-testid="setup-company-name" />
          </UFormField>
          <UFormField name="report_header" :label="t('settings.company.tagline')">
            <UInput v-model="reportHeader" class="w-full" :placeholder="t('settings.company.taglineHint')" :disabled="locked" data-testid="setup-company-tagline" />
          </UFormField>
          <UFormField name="company_registry" :label="t('settings.company.registry')">
            <UInput v-model="companyRegistry" dir="ltr" class="w-full" :disabled="locked" data-testid="setup-company-registry" />
          </UFormField>
          <UFormField name="city" :label="t('settings.company.city')">
            <UInput v-model="city" class="w-full" :disabled="locked" data-testid="setup-company-city" />
          </UFormField>
          <UFormField name="email" :label="t('settings.company.email')">
            <UInput v-model="email" type="email" dir="ltr" class="w-full" :disabled="locked" data-testid="setup-company-email" />
          </UFormField>
          <UFormField name="phone" :label="t('settings.company.phone')">
            <UInput v-model="phone" type="tel" dir="ltr" class="w-full" :disabled="locked" data-testid="setup-company-phone" />
          </UFormField>
        </div>

        <UAlert v-if="saveError" color="error" variant="subtle" role="alert" icon="i-lucide-circle-alert" :title="saveError" data-testid="setup-company-error" />
      </form>
    </SharedPageState>

    <!-- Always rendered so Skip remains available even on permission refusal or API failure -->
    <div class="flex flex-wrap items-center justify-between gap-2 border-t border-default pt-4">
      <UButton
        v-if="canRead"
        to="/settings/company"
        color="neutral"
        variant="ghost"
        size="sm"
        icon="i-lucide-external-link"
        :label="t('setup.company.openFullSettings')"
        @click="emit('navigate')"
      />
      <span v-else />
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          :label="t('setup.actions.skip')"
          :disabled="!hydrated || update.isPending.value || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-company-skip"
          @click="emit('skip')"
        />
        <UButton
          v-if="canRead && profile"
          type="submit"
          :form="formId"
          color="primary"
          :label="t('setup.actions.saveAndContinue')"
          :loading="update.isPending.value || props.busy"
          :disabled="!hydrated || update.isPending.value || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-company-save"
        />
      </div>
    </div>
  </div>
</template>

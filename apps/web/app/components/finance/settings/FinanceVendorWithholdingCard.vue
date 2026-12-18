<script setup lang="ts">
import { FinanceVendorWithholdingSchema, type FinanceSettings, type FinanceSettingsPatch, type FinanceVendorWithholding } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'

// The company's vendor-withholding policy: off, suggest or enforce for the bills of non-resident vendors. The value is
// per company and never inherited, so `can_manage` alone governs editing. A change is prospective: the server never edits
// posted bills, payments or taxes, and rechecks unpaid bills when they are next paid.
const props = defineProps<{
  settings: FinanceSettings
  canEdit: boolean
  /** Whether the caller may open the taxes list, where the archived withholding taxes are activated. */
  canReadTaxes: boolean
  reloadSettings: () => Promise<FinanceSettings>
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending: saving } = useSaveFinanceSettings()

const mode = ref<FinanceVendorWithholding>(props.settings.vendor_withholding)
// The value the draft was read from; a settings refresh that changed it locks the draft like a 409.
const baseline = ref(props.settings.vendor_withholding)

const error = ref<unknown>(null)
const conflict = ref(false)
const reloading = ref(false)
const reloadFailed = ref(false)
const fieldError = ref<string>()

const locked = computed(() => !hydrated.value || !props.canEdit || saving.value || reloading.value)
const dirty = computed(() => props.canEdit && mode.value !== props.settings.vendor_withholding)

const modeOptions = computed(() => FinanceVendorWithholdingSchema.options.map(value => ({
  value,
  label: t(`finance.settings.vendorWithholding.mode.options.${value}`),
  description: t(`finance.settings.vendorWithholding.mode.options.${value}Hint`),
})))

function syncFromSettings(next: FinanceSettings) {
  baseline.value = next.vendor_withholding
  mode.value = next.vendor_withholding
  fieldError.value = undefined
}

watch(() => props.settings, (next) => {
  if (!next || saving.value || reloading.value) return
  if (!dirty.value) {
    syncFromSettings(next)
    conflict.value = false
    error.value = null
    return
  }
  if (next.vendor_withholding !== baseline.value) {
    conflict.value = true
    error.value = new ApiError(409, 'conflict', t('app.settingsConflict'))
  }
})

const message = computed(() => {
  if (!error.value) return ''
  return conflict.value ? t('app.settingsConflict') : saveErrorMessage(error.value, t('errors.generic'), t('errors.saveUncertain'))
})

function chooseMode(value: string) {
  if (locked.value) return
  mode.value = value as FinanceVendorWithholding
  fieldError.value = undefined
}

function revert() {
  syncFromSettings(props.settings)
  error.value = null
  conflict.value = false
}

async function reload() {
  reloading.value = true
  reloadFailed.value = false
  try {
    syncFromSettings(await props.reloadSettings())
    error.value = null
    conflict.value = false
  } catch {
    reloadFailed.value = true
  } finally {
    reloading.value = false
  }
}

async function saveChanges() {
  if (locked.value || !dirty.value) return
  fieldError.value = undefined
  error.value = null
  conflict.value = false
  const patch: FinanceSettingsPatch = {
    vendor_withholding: mode.value,
    revision: props.settings.revision,
    effective_source_revision: props.settings.effective_source_revision,
  }
  try {
    syncFromSettings(await save(patch))
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 409 && cause.code === 'conflict') {
      conflict.value = true
      error.value = cause
      return
    }
    error.value = cause
    if (cause instanceof ApiError && cause.status === 422 && cause.field === 'vendor_withholding') {
      fieldError.value = t('finance.settings.vendorWithholding.errors.modeInvalid')
    }
  }
}
</script>

<template>
  <SharedSettingsCard
    id="vendor-withholding"
    :title="t('finance.settings.vendorWithholding.title')"
    :description="t('finance.settings.vendorWithholding.hint')"
    :can-edit="canEdit"
    :dirty="dirty"
    :saving="saving"
    :reloading="reloading"
    :conflict="conflict"
    :reload-failed="reloadFailed"
    :message="message"
    data-testid="finance-vendor-withholding-card"
    @save="saveChanges"
    @revert="revert"
    @reload="reload"
  >
    <UAlert
      v-if="!canEdit"
      color="info"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('finance.settings.vendorWithholding.readOnly')"
      data-testid="finance-vendor-withholding-readonly"
    />

    <UFormField
      name="vendor_withholding"
      :label="t('finance.settings.vendorWithholding.mode.label')"
      :description="t('finance.settings.vendorWithholding.mode.hint')"
      :error="fieldError"
    >
      <div data-testid="finance-vendor-withholding-mode">
        <SharedOptionCards
          :model-value="mode"
          :options="modeOptions"
          :disabled="locked"
          :label="t('finance.settings.vendorWithholding.mode.label')"
          @update:model-value="chooseMode"
        />
      </div>
    </UFormField>

    <UAlert
      color="info"
      variant="subtle"
      icon="i-lucide-receipt-text"
      :title="t('finance.settings.vendorWithholding.effectTitle')"
      :description="t('finance.settings.vendorWithholding.effect')"
      data-testid="finance-vendor-withholding-effect"
    />
    <UAlert
      color="info"
      variant="subtle"
      icon="i-lucide-git-branch"
      :title="t('finance.settings.vendorWithholding.scopeNoteTitle')"
      :description="t('finance.settings.vendorWithholding.scopeNote')"
      data-testid="finance-vendor-withholding-scope-note"
    />
    <UAlert
      color="info"
      variant="subtle"
      icon="i-lucide-percent"
      :title="t('finance.settings.vendorWithholding.taxesTitle')"
      :description="t('finance.settings.vendorWithholding.taxesHint')"
      data-testid="finance-vendor-withholding-taxes"
    >
      <template v-if="canReadTaxes" #actions>
        <UButton
          color="neutral"
          variant="outline"
          size="lg"
          icon="i-lucide-archive-restore"
          :to="{ path: '/settings/apps/finance/taxes', query: { kind: 'purchase', archived: 'true' } }"
          :label="t('finance.settings.vendorWithholding.taxesLink')"
          data-testid="finance-vendor-withholding-taxes-link"
        />
      </template>
    </UAlert>
  </SharedSettingsCard>
</template>

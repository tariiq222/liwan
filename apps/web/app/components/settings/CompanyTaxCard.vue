<script setup lang="ts">
import type { CompanyTax } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useSaveCompanyTax } from '@/composables/useCompanyTax'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { optionLocked, registrationChoice, taxDraft, taxErrorKey, taxUpdate, type CompanyTaxDraft, type CompanyTaxPriceMode, type CompanyTaxRegistration } from '@/composables/companyTax'

// The establishment's tax setup split into two non-overlapping choices: whether it is registered for VAT, and what the
// price typed on a product means. Stock stores the price mode once and locks it after the first accounting entry, so the
// card shows one clear notice and disables both price mode options once locked while registration stays changeable.
const props = defineProps<{ tax: CompanyTax; vatNumber?: string | null; reloadTax: () => Promise<CompanyTax> }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const toast = useToast()
const { mutateAsync: saveTax } = useSaveCompanyTax()

const canEdit = computed(() => props.tax.can_change)
// Why the card is read-only, from the real fact: a branch changes it from the main company; a root session without the
// VAT right names the missing permission; a root session that holds the right and is still refused is in a read-only
// state (seat or subscription), whose own notice the shell shows, so the card adds no reason of its own.
const readOnlyReason = computed(() => {
  if (!props.tax.is_root_session) return t('settings.company.tax.changedFromRoot')
  return can('settings.company.vat.manage') ? undefined : t('settings.company.vatManageHint')
})

const { draft, state, save, revert, reload } = useSettingsForm<CompanyTax, CompanyTaxDraft>({
  source: () => props.tax,
  read: taxDraft,
  save: async (values, latest) => {
    const patch = taxUpdate(latest, values)
    if (!patch) return latest
    // Registering needs the VAT number of the company profile, the same rule the profile card states first.
    // When the profile is not loaded (undefined), let the server validate authoritatively instead of blocking locally.
    if (patch.registered && props.vatNumber !== undefined && !String(props.vatNumber ?? '').trim()) {
      throw new ApiError(422, 'invalid_vat', t('settings.company.errors.vatRequired'), 'vat')
    }
    try {
      const saved = await saveTax(patch)
      toast.add({ title: t('settings.company.tax.saved'), color: 'success' })
      return saved
    } catch (error) {
      // The server's own text is developer-facing; the card shows the owning locale message in either language.
      const key = taxErrorKey(error)
      if (!key) throw error
      const status = error instanceof ApiError ? error.status : 0
      const code = error instanceof ApiError ? error.code : 'http_error'
      throw new ApiError(status, code, t(key))
    }
  },
  reload: () => props.reloadTax(),
})
const locked = computed(() => !hydrated.value || !canEdit.value || state.value.saving || state.value.reloading)
const registration = computed<CompanyTaxRegistration>(() => registrationChoice(draft.value))
const registrationOptions = computed(() => ([
  {
    value: 'unregistered' as const,
    label: t('settings.company.tax.registration.unregistered.label'),
    description: t('settings.company.tax.registration.unregistered.hint'),
  },
  {
    value: 'registered' as const,
    label: t('settings.company.tax.registration.registered.label'),
    description: t('settings.company.tax.registration.registered.hint'),
  },
]))
const priceModes = computed(() => (['included', 'added'] as const).map((mode: CompanyTaxPriceMode) => ({
  value: mode,
  label: t(`settings.company.tax.choices.${mode}.label`),
  description: t(`settings.company.tax.choices.${mode}.hint`),
  disabled: props.tax.locked || optionLocked(props.tax, mode),
  locked: props.tax.locked,
})))
const priceModeHint = computed(() => {
  if (props.tax.locked) return t('settings.company.tax.priceModeLockedHint')
  return t(draft.value.registered ? 'settings.company.tax.priceMode.activeHint' : 'settings.company.tax.priceMode.futureHint')
})

function pickRegistration(value: string) {
  draft.value.registered = value === 'registered'
}
function pickPriceMode(mode: string) {
  draft.value.priceMode = mode as CompanyTaxPriceMode
}
</script>

<template>
  <SharedSettingsCard id="tax" v-bind="state" :title="t('settings.company.tax.title')" :description="t('settings.company.tax.hint')" :can-edit="canEdit" data-testid="company-tax" @save="save" @revert="revert" @reload="reload">
    <div v-if="!canEdit && readOnlyReason">
      <UAlert color="info" variant="subtle" icon="i-lucide-lock" :description="readOnlyReason" data-testid="company-tax-readonly" />
    </div>
    <SharedSettingRow stacked :label="t('settings.company.tax.registration.label')">
      <SharedOptionCards :model-value="registration" :options="registrationOptions" :disabled="locked" :label="t('settings.company.tax.registration.label')" data-testid="company-tax-choice" @update:model-value="pickRegistration" />
    </SharedSettingRow>
    <SharedSettingRow stacked :label="t('settings.company.tax.priceMode.label')" :description="priceModeHint">
      <div class="grid gap-3">
        <SharedOptionCards :model-value="draft.priceMode" :options="priceModes" :disabled="locked" :label="t('settings.company.tax.priceMode.label')" data-testid="company-tax-price-mode" @update:model-value="pickPriceMode" />
        <UAlert
          :color="tax.locked ? 'info' : 'warning'"
          variant="subtle"
          :icon="tax.locked ? 'i-lucide-lock' : 'i-lucide-triangle-alert'"
          :description="t(tax.locked ? 'settings.company.tax.lockedNotice' : 'settings.company.tax.lockNotice')"
          data-testid="company-tax-lock"
        />
      </div>
    </SharedSettingRow>
  </SharedSettingsCard>
</template>

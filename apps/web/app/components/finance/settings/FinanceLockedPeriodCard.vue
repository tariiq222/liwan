<script setup lang="ts">
import { FinanceLockedBillDateSchema, FinanceLockedDepreciationSchema, type FinanceLockedBillDate, type FinanceLockedDepreciation, type FinanceSettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'

const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending } = useSaveFinanceSettings()
const message = ref('')

const locked = computed(() => !hydrated.value || !props.canEdit || isPending.value)
const depreciationItems = computed(() => FinanceLockedDepreciationSchema.options.map(value => ({ value, label: t(`finance.sections.lockedPeriod.depreciation.options.${value}`) })))
const billDateItems = computed(() => FinanceLockedBillDateSchema.options.map(value => ({ value, label: t(`finance.sections.lockedPeriod.billDate.options.${value}`) })))

// Each choice saves at the revision the page read. Keep showing the saved value until the server confirms the write.
async function choose(change: { locked_depreciation: FinanceLockedDepreciation } | { locked_bill_date: FinanceLockedBillDate }) {
  const unchanged = 'locked_depreciation' in change
    ? change.locked_depreciation === props.settings.locked_depreciation
    : change.locked_bill_date === props.settings.locked_bill_date
  if (locked.value || unchanged) return
  message.value = ''
  try {
    await save({ ...change, revision: props.settings.revision })
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
      message.value = t('app.settingsConflict')
      await props.reloadSettings().catch(() => { message.value = t('errors.generic') })
    } else if (error instanceof ApiError && error.code === 'assets_draft_in_locked_period') {
      message.value = t('finance.sections.lockedPeriod.assets_draft_in_locked_period')
    } else {
      message.value = saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
    }
  }
}
</script>

<template>
  <SharedSettingsList id="locked-period" :title="t('finance.sections.lockedPeriod.title')" :description="t('finance.sections.lockedPeriod.hint')" :can-edit="canEdit" :message="message" data-testid="finance-locked-period">
    <li>
      <SharedSettingRow :label="t('finance.sections.lockedPeriod.depreciation.label')" :description="t(`finance.sections.lockedPeriod.depreciation.options.${settings.locked_depreciation}Hint`)">
        <USelect :model-value="settings.locked_depreciation" :items="depreciationItems" class="w-64 max-w-full" :disabled="locked" :loading="isPending" :aria-label="t('finance.sections.lockedPeriod.depreciation.label')" data-testid="finance-locked-depreciation-select" @update:model-value="value => choose({ locked_depreciation: value })" />
      </SharedSettingRow>
    </li>
    <li>
      <SharedSettingRow :label="t('finance.sections.lockedPeriod.billDate.label')" :description="t(`finance.sections.lockedPeriod.billDate.options.${settings.locked_bill_date}Hint`)">
        <USelect :model-value="settings.locked_bill_date" :items="billDateItems" class="w-64 max-w-full" :disabled="locked" :loading="isPending" :aria-label="t('finance.sections.lockedPeriod.billDate.label')" data-testid="finance-locked-bill-date-select" @update:model-value="value => choose({ locked_bill_date: value })" />
      </SharedSettingRow>
    </li>
  </SharedSettingsList>
</template>

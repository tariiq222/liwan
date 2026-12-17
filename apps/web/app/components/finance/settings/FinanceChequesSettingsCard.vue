<script setup lang="ts">
import type { FinanceSettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { financeErrorKey } from '../invoices/invoiceErrors'
import { financeErrorMessage } from '../financeErrors'

const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending } = useSaveFinanceSettings()
const message = ref('')
const fieldError = ref('')
const enabled = computed(() => props.settings.modules.cheques)
const on = computed(() => props.settings.cheques_postdated === 'on')
const locked = computed(() => !hydrated.value || !props.canEdit || isPending.value || !enabled.value)

async function choose(value: boolean) {
  const next = value ? 'on' : 'off'
  if (locked.value || next === props.settings.cheques_postdated) return
  message.value = ''
  fieldError.value = ''
  try {
    await save({ cheques_postdated: next, revision: props.settings.revision })
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
      message.value = t('app.settingsConflict')
      await props.reloadSettings().catch(() => { message.value = t('errors.generic') })
      return
    }
    const text = financeErrorMessage(error, financeErrorKey, t)
    if (error instanceof ApiError && (error.code === 'postdated_cheques_open' || error.code === 'module_disabled')) fieldError.value = text
    else message.value = error instanceof ApiError ? text : saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
  }
}
</script>

<template>
  <SharedSettingsList id="cheques" :title="t('financeCheques.settings.title')" :description="t('financeCheques.settings.hint')" :can-edit="canEdit" :message="message" data-testid="finance-cheques-settings">
    <li>
      <SharedSettingRow :label="t('financeCheques.settings.postdated')" :description="enabled ? t('financeCheques.settings.postdatedHint') : t('financeCheques.settings.moduleOff')">
        <UFormField :error="fieldError">
          <USwitch :model-value="on" :disabled="locked" :loading="isPending" :aria-label="t('financeCheques.settings.postdated')" data-testid="finance-cheques-postdated" @update:model-value="choose" />
        </UFormField>
      </SharedSettingRow>
    </li>
  </SharedSettingsList>
</template>

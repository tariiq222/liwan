<script setup lang="ts">
import { FINANCE_MODULE_KEYS, type FinanceModuleKey, type FinanceSettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'
import { financeErrorMessage } from '../financeErrors'
import { financeErrorKey } from '../invoices/invoiceErrors'

// The optional sections of Finance, one switch each. A switch saves on its own (values inline, like every settings list)
// with the revision the page holds. Switching a section off hides it and keeps its data; the server may refuse (a record
// still depends on it), and the refusal shows at that switch. A stale revision (409) reloads the current values first.
const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save } = useSaveFinanceSettings()
const busy = ref<FinanceModuleKey | null>(null)
const refusal = ref<{ key: FinanceModuleKey; message: string } | null>(null)
const message = ref('')
const confirmingDisableApprovals = ref(false)
const confirmingDisableRecurring = ref(false)

const locked = computed(() => !hydrated.value || !props.canEdit || busy.value !== null)
const refusedKey = (error: ApiError): FinanceModuleKey | null => {
  const key = error.field?.replace(/^modules\./, '')
  return FINANCE_MODULE_KEYS.find(candidate => candidate === key) ?? null
}

const errorText = (error: unknown) => error instanceof ApiError
  ? financeErrorMessage(error, financeErrorKey, t)
  : saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))

async function applyToggle(key: FinanceModuleKey, value: boolean) {
  if (locked.value || props.settings.modules[key] === value) return
  busy.value = key
  refusal.value = null
  message.value = ''
  try {
    await save({ modules: { [key]: value }, revision: props.settings.revision })
    confirmingDisableApprovals.value = false
    confirmingDisableRecurring.value = false
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
      message.value = t('app.settingsConflict')
      await props.reloadSettings().catch(() => { message.value = t('errors.generic') })
    } else if (error instanceof ApiError && error.status === 422 && refusedKey(error)) {
      // A refusal of a switched-off section (for example `cheques_unsettled`) is worded for the user and stays at its switch.
      refusal.value = { key: refusedKey(error)!, message: errorText(error) }
    } else {
      message.value = errorText(error)
    }
  } finally {
    busy.value = null
  }
}

async function toggle(key: FinanceModuleKey, value: boolean) {
  if (locked.value || props.settings.modules[key] === value) return
  if (key === 'approvals' && !value && props.settings.pending_approval_count > 0) {
    confirmingDisableApprovals.value = true
    return
  }
  if (key === 'recurring' && !value && props.settings.scheduled_document_count > 0) {
    confirmingDisableRecurring.value = true
    return
  }
  await applyToggle(key, value)
}
</script>

<template>
  <SharedSettingsList id="modules" :title="t('finance.sections.title')" :description="t('finance.sections.hint')" :can-edit="canEdit" :message="message">
    <li v-for="key in FINANCE_MODULE_KEYS" :key="key" :data-testid="`finance-module-${key}`">
      <SharedSettingRow :label="t(`finance.sections.modules.${key}.title`)" :description="t(`finance.sections.modules.${key}.hint`)">
        <UFormField :error="refusal?.key === key ? refusal.message : undefined">
          <USwitch :model-value="settings.modules[key]" :disabled="locked" :loading="busy === key" :aria-label="t(`finance.sections.modules.${key}.title`)" :data-testid="`finance-module-switch-${key}`" @update:model-value="value => toggle(key, value)" />
        </UFormField>
      </SharedSettingRow>
      <SharedInlineConfirm
        v-if="key === 'approvals' && confirmingDisableApprovals"
        class="mt-3"
        color="warning"
        :title="t('finance.sections.approvalsDisable.title')"
        :description="t('finance.sections.approvalsDisable.description', { count: settings.pending_approval_count }, settings.pending_approval_count)"
        :confirm-label="t('finance.sections.approvalsDisable.confirm')"
        :pending="busy === 'approvals'"
        :disabled="locked"
        data-testid="finance-approvals-disable-confirm"
        @confirm="applyToggle('approvals', false)"
        @cancel="confirmingDisableApprovals = false"
      />
      <SharedInlineConfirm
        v-if="key === 'recurring' && confirmingDisableRecurring"
        class="mt-3"
        color="warning"
        :title="t('finance.sections.recurringDisable.title')"
        :description="t('finance.sections.recurringDisable.description', { count: settings.scheduled_document_count }, settings.scheduled_document_count)"
        :confirm-label="t('finance.sections.recurringDisable.confirm')"
        :pending="busy === 'recurring'"
        :disabled="locked"
        data-testid="finance-recurring-disable-confirm"
        @confirm="applyToggle('recurring', false)"
        @cancel="confirmingDisableRecurring = false"
      />
    </li>
  </SharedSettingsList>
</template>

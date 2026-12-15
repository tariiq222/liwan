<script setup lang="ts">
import { FinanceStatementLockedLinesSchema, type FinanceSettings, type FinanceStatementLockedLines } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'

// How a bank statement import treats the lines dated inside a locked period. The choice saves on its own with the
// revision the page holds, like the section switches; it affects future imports only. A stale revision (409) reloads
// the current values first.
const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: save, isPending } = useSaveFinanceSettings()
const message = ref('')

const locked = computed(() => !hydrated.value || !props.canEdit || isPending.value)
const items = FinanceStatementLockedLinesSchema.options.map(value => ({ value, label: t(`finance.sections.statementLockedLines.options.${value}`) }))

async function choose(value: FinanceStatementLockedLines) {
  if (locked.value || props.settings.statement_locked_lines === value) return
  message.value = ''
  try {
    await save({ statement_locked_lines: value, revision: props.settings.revision })
  } catch (error) {
    if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
      message.value = t('app.settingsConflict')
      await props.reloadSettings().catch(() => { message.value = t('errors.generic') })
    } else {
      message.value = saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
    }
  }
}
</script>

<template>
  <SharedSettingsList id="bank-import" :title="t('finance.sections.statementLockedLines.title')" :description="t('finance.sections.statementLockedLines.hint')" :can-edit="canEdit" :message="message">
    <li data-testid="finance-statement-locked-lines">
      <SharedSettingRow :label="t('finance.sections.statementLockedLines.label')" :description="t(`finance.sections.statementLockedLines.options.${settings.statement_locked_lines}Hint`)">
        <USelect :model-value="settings.statement_locked_lines" :items="items" class="w-64" :disabled="locked" :loading="isPending" :aria-label="t('finance.sections.statementLockedLines.label')" data-testid="finance-statement-locked-lines-select" @update:model-value="value => choose(value as FinanceStatementLockedLines)" />
      </SharedSettingRow>
    </li>
  </SharedSettingsList>
</template>

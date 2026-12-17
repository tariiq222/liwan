<script setup lang="ts">
import { FinanceAutoMatchScopeSchema, type FinanceAutoMatchScope, type FinanceSettings } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useSaveFinanceSettings } from '@/composables/finance/useFinanceSettings'

// What the automatic matching of a bank statement does (company scope; future matching only). `certain_only` reconciles
// only the lines with one certain open item; `rules_with_review` also proposes the reconciliation rules, each waiting for a
// person. Going back to `certain_only` removes the pending proposals, so it asks first; the rules themselves are kept.
// The choice saves on its own with the revision the page holds, and a stale revision (409) reloads the current values.
const props = defineProps<{ settings: FinanceSettings; canEdit: boolean; reloadSettings: () => Promise<FinanceSettings> }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const { mutateAsync: save, isPending } = useSaveFinanceSettings()
const message = ref('')
const confirmingBack = ref(false)

const locked = computed(() => !hydrated.value || !props.canEdit || isPending.value)
const items = FinanceAutoMatchScopeSchema.options.map(value => ({ value, label: t(`finance.sections.autoMatchScope.options.${value}`) }))
const links = computed(() => can('finance.bank.read')
  ? [{ value: 'rules', label: t('finance.sections.autoMatchScope.links.rules'), to: '/settings/apps/finance/reconcile-models' }]
  : [])

async function write(value: FinanceAutoMatchScope) {
  message.value = ''
  try {
    await save({ auto_match_scope: value, revision: props.settings.revision })
    confirmingBack.value = false
  } catch (error) {
    confirmingBack.value = false
    if (error instanceof ApiError && error.status === 409 && error.code === 'conflict') {
      message.value = t('app.settingsConflict')
      await props.reloadSettings().catch(() => { message.value = t('errors.generic') })
    } else {
      message.value = saveErrorMessage(error, t('errors.generic'), t('errors.saveUncertain'))
    }
  }
}

async function choose(value: FinanceAutoMatchScope) {
  if (locked.value || props.settings.auto_match_scope === value) return
  if (value === 'certain_only') {
    confirmingBack.value = true
    return
  }
  await write(value)
}
</script>

<template>
  <SharedSettingsList id="bank-reconcile" :title="t('finance.sections.autoMatchScope.title')" :description="t('finance.sections.autoMatchScope.hint')" :can-edit="canEdit" :message="message">
    <li data-testid="finance-auto-match-scope">
      <SharedSettingRow :label="t('finance.sections.autoMatchScope.label')" :description="t(`finance.sections.autoMatchScope.options.${settings.auto_match_scope}Hint`)">
        <USelect :model-value="settings.auto_match_scope" :items="items" class="w-64 max-w-full" :disabled="locked" :loading="isPending" :aria-label="t('finance.sections.autoMatchScope.label')" data-testid="finance-auto-match-scope-select" @update:model-value="value => choose(value as FinanceAutoMatchScope)" />
      </SharedSettingRow>
    </li>
    <li v-if="confirmingBack">
      <SharedInlineConfirm
        :title="t('finance.sections.autoMatchScope.confirm.title')"
        :description="t('finance.sections.autoMatchScope.confirm.description')"
        :confirm-label="t('finance.sections.autoMatchScope.confirm.action')"
        color="warning"
        :pending="isPending"
        :disabled="locked"
        @confirm="write('certain_only')"
        @cancel="confirmingBack = false"
      />
    </li>
    <li v-if="links.length">
      <SharedSettingRow :label="t('finance.sections.autoMatchScope.links.label')" :description="t('finance.sections.autoMatchScope.links.hint')">
        <SharedSegmentedControl class="flex-wrap" mode="actions" :label="t('finance.sections.autoMatchScope.links.label')" :items="links" />
      </SharedSettingRow>
    </li>
  </SharedSettingsList>
</template>

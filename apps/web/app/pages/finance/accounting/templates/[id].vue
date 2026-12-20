<script setup lang="ts">
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { ApiError } from '@/composables/useApi'
import { useDeleteFinanceEntryTemplate, useFinanceEntryTemplate } from '@/composables/finance/useFinanceRecurring'
import { owningListBack, recordChildTo } from '@/utils/recordListOrigin'
import { financeErrorMessage } from '@/components/finance/financeErrors'
import FinanceEntryTemplateLines from '@/components/finance/templates/FinanceEntryTemplateLines.vue'
import { TEMPLATES_PATH, templateErrorKey, templateRecordPath } from '@/components/finance/templates/templateModel'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()

const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const isGenerate = computed(() => route.path === `/finance/accounting/templates/${route.params.id}/entries/new`)
const isDetail = computed(() => route.path === `/finance/accounting/templates/${route.params.id}` || isGenerate.value)

const query = useFinanceEntryTemplate(computed(() => isDetail.value && validId.value ? id.value : null))
const template = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, [TEMPLATES_PATH], route.hash))
const canManage = computed(() => can('finance.entries.manage'))

const inputLineCount = computed(() => template.value?.lines.filter(line => line.kind === 'input').length ?? 0)
const computedLineCount = computed(() => template.value?.lines.filter(line => line.kind === 'computed').length ?? 0)

const headerTags = computed<PageHeaderTag[]>(() => template.value
  ? [{ label: template.value.journal.name, kind: 'category', icon: 'i-lucide-book-open', testId: 'finance-template-journal' }]
  : [])

const generateTo = computed(() => validId.value ? recordChildTo(`${templateRecordPath(id.value)}/entries/new`, route.query, [TEMPLATES_PATH], route.hash) : TEMPLATES_PATH)
const editTo = computed(() => validId.value ? recordChildTo(`${templateRecordPath(id.value)}/edit`, route.query, [TEMPLATES_PATH], route.hash) : TEMPLATES_PATH)

const confirmingDelete = ref(false)
const deleteError = ref('')
const removal = useDeleteFinanceEntryTemplate()

const menuActions = computed<RowAction[]>(() => {
  if (!template.value || !canManage.value) return []
  return [{
    label: t('finance.recurring.templates.actions.delete'),
    icon: 'i-lucide-trash-2',
    destructive: true,
    onSelect: () => {
      deleteError.value = ''
      confirmingDelete.value = true
    },
  }]
})

async function confirmDelete() {
  if (!template.value || !hydrated.value || removal.isPending.value) return
  deleteError.value = ''
  try {
    await removal.mutateAsync(template.value.id)
    confirmingDelete.value = false
    await navigateTo(backTo.value, { replace: true })
  } catch (cause) {
    deleteError.value = financeErrorMessage(cause, templateErrorKey, t)
  }
}
</script>

<template>
  <SharedRecordPage
    v-if="isDetail"
    :keep-content="!!template"
    :title="template?.name || t('finance.recurring.templates.recordTitle')"
    :tags="headerTags"
    :back-to="isGenerate ? undefined : backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="template && canManage" #actions>
      <UButton color="primary" icon="i-lucide-file-plus" :disabled="!hydrated || removal.isPending.value" :to="generateTo" :label="t('finance.recurring.templates.actions.generate')" data-testid="finance-template-generate-btn" @click="!hydrated && $event.preventDefault()" />
      <UButton color="neutral" variant="outline" icon="i-lucide-pencil" :disabled="!hydrated || removal.isPending.value" :to="editTo" :label="t('app.edit')" data-testid="finance-template-edit-btn" @click="!hydrated && $event.preventDefault()" />
      <SharedRowActions v-if="menuActions.length" :actions="menuActions" :label="t('finance.recurring.templates.actions.menuFor', { name: template.name })" :disabled="removal.isPending.value" />
    </template>

    <UAlert v-if="deleteError" role="alert" color="error" variant="subtle" :title="deleteError" data-testid="finance-template-delete-error" />
    <SharedInlineConfirm
      v-if="template && confirmingDelete"
      color="error"
      :title="t('finance.recurring.templates.deleteConfirmTitle', { name: template.name })"
      :description="t('finance.recurring.templates.deleteConfirmDescription')"
      :confirm-label="t('finance.recurring.templates.actions.delete')"
      :pending="removal.isPending.value"
      :disabled="!hydrated"
      data-testid="finance-template-delete-confirm"
      @confirm="confirmDelete"
      @cancel="confirmingDelete = false; deleteError = ''"
    />

    <template v-if="template">
      <SharedRecordHero icon="i-lucide-file-spreadsheet" tone="info" data-testid="finance-template-hero">
        <template #title>
          <span>{{ template.name }}</span>
        </template>
        <template #meta>
          <span>{{ template.journal.name }}</span>
          <span v-if="template.ref">{{ template.ref }}</span>
        </template>
        <SharedMetricTile density="compact" :label="t('finance.recurring.templates.metrics.inputLines')" :value="inputLineCount" />
        <SharedMetricTile density="compact" :label="t('finance.recurring.templates.metrics.computedLines')" :value="computedLineCount" />
      </SharedRecordHero>
      <FinanceEntryTemplateLines :lines="template.lines" />
    </template>

    <template v-if="template" #aside>
      <SharedPropertiesPanel>
        <SharedPropertyRow :label="t('finance.recurring.templates.columns.journal')" :value="template.journal.name" />
        <SharedPropertyRow :label="t('finance.recurring.templates.columns.ref')" :value="template.ref || null" />
        <SharedPropertyRow :label="t('finance.recurring.templates.metrics.totalLines')" :value="template.lines.length" />
      </SharedPropertiesPanel>
    </template>
  </SharedRecordPage>
  <NuxtPage />
</template>

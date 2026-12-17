<script setup lang="ts">
import type { JournalEntryDetail } from '@liwan/contracts'
import { entryRecordPath } from '@/components/finance/accounting/entryPaths'
import FinanceTemplateGenerateForm from '@/components/finance/templates/FinanceTemplateGenerateForm.vue'
import { TEMPLATES_PATH, templateRecordPath } from '@/components/finance/templates/templateModel'
import { useFinanceEntryTemplate } from '@/composables/finance/useFinanceRecurring'
import { recordParentTo } from '@/utils/recordListOrigin'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canManage = computed(() => can('finance.entries.manage'))
const query = useFinanceEntryTemplate(computed(() => validId.value && canManage.value ? id.value : null))
const template = computed(() => query.data.value)
const backTo = computed(() => validId.value ? recordParentTo(templateRecordPath(id.value), {
  ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
}, [TEMPLATES_PATH], route.hash) : TEMPLATES_PATH)

function created(entry: JournalEntryDetail) {
  const origin = validId.value ? templateRecordPath(id.value) : TEMPLATES_PATH
  void navigateTo({ path: entryRecordPath(entry.id), query: { returnTo: origin } }, { replace: true })
}
</script>

<template>
  <SharedCreatePanel size="wide" :title="t('finance.recurring.generate.title')" :description="template?.name" :back-to="backTo">
    <SharedForbiddenState v-if="!canManage" :description="t('financeAccounting.forbidden')" />
    <SharedPageState v-else empty-icon="i-lucide-file-spreadsheet" :loading="query.isLoading.value" :error="query.error.value" :empty="!template" :empty-text="t('errors.notFound')" @retry="query.refetch">
      <FinanceTemplateGenerateForm v-if="template" :key="template.id" :template="template" :back-to="backTo" @created="created" />
    </SharedPageState>
  </SharedCreatePanel>
</template>

<script setup lang="ts">
import FinanceScheduleForm from '@/components/finance/schedule/FinanceScheduleForm.vue'
import { ENTRIES_PATH, entryRecordPath, entryTitle } from '@/components/finance/accounting/entryPaths'
import { TEMPLATES_PATH } from '@/components/finance/templates/templateModel'
import { readFinanceActions } from '@/components/finance/financeActions'
import { useFinanceEntry } from '@/composables/finance/useFinanceEntries'
import { recordParentTo } from '@/utils/recordListOrigin'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canPost = computed(() => can('finance.entries.post'))
const query = useFinanceEntry(computed(() => validId.value && canPost.value ? id.value : null))
const entry = computed(() => query.data.value)
const actions = computed(() => entry.value ? readFinanceActions(entry.value) : null)
const allowsSchedule = computed(() => Boolean(actions.value?.can('schedule')))
const blockedReason = computed(() => actions.value?.blockedReason('schedule') ?? null)
const title = computed(() => entry.value ? entryTitle(entry.value, t('financeAccounting.draftNumber')) : undefined)
const backTo = computed(() => validId.value ? recordParentTo(entryRecordPath(id.value), {
  ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
}, [ENTRIES_PATH, TEMPLATES_PATH], route.hash) : ENTRIES_PATH)
const saved = () => navigateTo(backTo.value, { replace: true })
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('finance.recurring.schedule.pageTitle')" :description="title" :back-to="backTo" />
    <SharedForbiddenState v-if="!canPost" :description="t('financeAccounting.forbidden')" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="query.error.value" :empty="!entry" :empty-text="t('errors.notFound')" @retry="query.refetch">
      <FinanceScheduleForm v-if="entry && allowsSchedule" :key="entry.id" family="entries" :record-id="entry.id" :record-date="entry.date" :schedule="entry.schedule" :back-to="backTo" @saved="saved" />
      <UAlert v-else color="warning" variant="subtle" :title="blockedReason ? t(`finance.actionBlocked.${blockedReason}`) : t('finance.recurring.errors.notSchedulable')" />
    </SharedPageState>
  </SharedPageContainer>
</template>

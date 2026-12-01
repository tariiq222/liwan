<script setup lang="ts">
definePageMeta({ path: '/account/onboarding' })
import type { TableColumn } from '@nuxt/ui'
import type { HrOwnOnboardingStep } from '@liwan/contracts'
import type { StatusTone } from '@liwan/ui/app/utils/statusTone'
import { ApiError } from '@/composables/useApi'
import { formatDate } from '@liwan/ui/app/utils/formatDate'

// The onboarding steps assigned to the caller: the employee sees their own tasks and marks each one done.
const { t } = useI18n()
const hydrated = useHydrated()
// Anyone a step is assigned to (the new employee, their manager or coach) sees it; no employee record is needed.
const steps = useMyHrOnboardingSteps()
const complete = useCompleteMyHrOnboardingStep()
const items = computed(() => steps.data.value?.items ?? [])
const showEmpty = computed(() => !steps.isLoading.value && !steps.error.value && items.value.length === 0)
const actionError = ref('')
const pendingId = ref<number | null>(null)

const columns = computed<TableColumn<HrOwnOnboardingStep>[]>(() => [
  { id: 'summary', header: t('hr.self.onboardingColumns.summary'), meta: { class: { th: 'min-w-56', td: 'max-w-0' } } },
  { id: 'date_deadline', header: t('hr.self.onboardingColumns.deadline'), meta: { class: { th: 'w-36', td: 'w-36 whitespace-nowrap' } } },
  { id: 'action', header: '', meta: { class: { th: 'w-32', td: 'w-32 whitespace-nowrap text-end' } } },
])
const stateTone = (state: HrOwnOnboardingStep['state']): StatusTone => (state === 'overdue' ? 'destructive' : state === 'today' ? 'warning' : 'neutral')

async function finish(step: HrOwnOnboardingStep) {
  if (!hydrated.value || complete.isPending.value) return
  actionError.value = ''
  pendingId.value = step.id
  try {
    await complete.mutateAsync(step.id)
  } catch (cause) {
    actionError.value = cause instanceof ApiError ? cause.message : t('errors.generic')
  } finally { pendingId.value = null }
}
</script>

<template>
  <SharedListPage :title="t('hr.self.onboarding')" back-to="/account" :back-label="t('nav.account')">
    <UAlert v-if="actionError" role="alert" color="error" variant="subtle" :title="actionError" data-testid="hr-onboarding-mine-error" />
    <SharedListCard>
      <SharedPageState :error="steps.error.value" :keep-content="items.length > 0" @retry="steps.refetch">
        <SharedEmptyState icon="i-lucide-user-plus" v-if="showEmpty" class="m-(--liwan-card-pad-dense)" :title="t('hr.self.onboardingEmptyTitle')" :description="t('hr.self.onboardingEmptyHint')" />
        <SharedDataTable v-else bare :rows="items" :columns="columns" row-key="id" :loading="steps.isLoading.value" :caption="t('hr.self.onboarding')" data-testid="hr-onboarding-mine-table">
          <template #summary-cell="{ row }"><span class="block min-w-0 truncate font-semibold text-highlighted">{{ row.original.summary }}</span></template>
          <template #date_deadline-cell="{ row }">
            <SharedStatusBadge size="sm" :tone="stateTone(row.original.state)" :label="formatDate(row.original.date_deadline)" />
          </template>
          <template #action-cell="{ row }">
            <UButton size="sm" color="neutral" variant="outline" :disabled="!hydrated || complete.isPending.value" :loading="pendingId === row.original.id" :label="t('hr.self.onboardingDone')" data-testid="hr-onboarding-mine-done" @click="finish(row.original)" />
          </template>
          <template #mobile-row="{ row }">
            <p class="font-semibold text-highlighted">{{ row.summary }}</p>
            <div class="mt-1">
              <SharedStatusBadge size="sm" :tone="stateTone(row.state)" :label="formatDate(row.date_deadline)" />
            </div>
            <UButton class="mt-2" size="sm" color="neutral" variant="outline" :disabled="!hydrated || complete.isPending.value" :loading="pendingId === row.id" :label="t('hr.self.onboardingDone')" @click="finish(row)" />
          </template>
        </SharedDataTable>
      </SharedPageState>
    </SharedListCard>
  </SharedListPage>
</template>

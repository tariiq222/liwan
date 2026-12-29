<script setup lang="ts">
import CrmSalesRequestDetails from './CrmSalesRequestDetails.vue'
import { useCrmSalesRequests, useReviewCrmSalesRequest } from '@/composables/crm/useCrmSalesRequests'

const { t } = useI18n()
const page = ref(1)
const query = useCrmSalesRequests(page)
const review = useReviewCrmSalesRequest()
const hydrated = useHydrated()
const toast = useToast()
const rows = computed(() => query.data.value?.items ?? [])
watch(() => query.data.value?.total, total => {
  if (total !== undefined) page.value = Math.min(page.value, Math.max(1, Math.ceil(total / 20)))
})
async function finish(id: number) {
  try {
    await review.mutateAsync(id)
  } catch {
    toast.add({ title: t('crm.salesRequest.reviewFailed'), color: 'error' })
  }
}
</script>

<template>
  <SharedRecordSection v-if="rows.length || query.error.value" id="sales-review" variant="panel" :title="t('crm.salesRequest.review')" data-testid="crm-sales-review">
    <p class="mb-4 text-sm text-muted">{{ t('crm.salesRequest.reviewHint') }}</p>
    <SharedPageState v-if="query.error.value" :error="query.error.value" @retry="query.refetch()" />
    <ul v-else class="divide-y divide-default">
      <li v-for="request in rows" :key="request.id" class="grid gap-3 py-4 first:pt-0">
        <CrmSalesRequestDetails :request="request" />
        <UButton class="justify-self-end" color="neutral" variant="outline" :disabled="!hydrated || review.isPending.value" :loading="review.isPending.value && review.variables.value === request.id" :label="t('crm.salesRequest.reviewed')" @click="finish(request.id)" />
      </li>
    </ul>
    <UPagination v-if="(query.data.value?.total ?? 0) > 20" v-model:page="page" :items-per-page="20" :total="query.data.value?.total ?? 0" :disabled="!hydrated || query.isPending.value" />
  </SharedRecordSection>
</template>

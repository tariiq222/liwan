<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { PurchaseRecordListSchema } from '@liwan/contracts'

const { t } = useI18n()
const { $api } = useApi()
const records = useQuery({
  queryKey: ['purchase', 'records'],
  queryFn: () => $api('/api/v1/purchase/records', { schema: PurchaseRecordListSchema }),
})
const items = computed(() => records.data.value?.items ?? [])
</script>

<template>
  <SharedPageContainer width="list">
    <SharedPageHeader :title="t('purchase.title')" />
    <SharedPageState
      :loading="records.isPending.value"
      :error="records.error.value"
      :empty="items.length === 0"
      :empty-text="t('purchase.empty')"
      @retry="records.refetch()"
    >
      <ul class="divide-y divide-default rounded-card ring ring-default">
        <li v-for="item in items" :key="item.id" class="px-4 py-3 text-start">
          {{ item.name }}
        </li>
      </ul>
    </SharedPageState>
  </SharedPageContainer>
</template>

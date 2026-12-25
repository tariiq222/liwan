<script setup lang="ts">
import type { TrackedChange } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { CUSTOMER_HISTORY_PAGE_SIZE, useCustomerHistory } from '@/composables/customers/useCustomers'

// The read-only log of who was responsible for a customer, newest first and paged: who changed it, when, from whom to whom.
const props = defineProps<{ customerId: number }>()
const { t } = useI18n()
const hydrated = useHydrated()
const page = ref(1)
const query = useCustomerHistory(() => props.customerId, page)
const rows = computed(() => query.data.value?.items ?? [])
const total = computed(() => query.data.value?.total ?? 0)
const pages = computed(() => Math.max(1, Math.ceil(total.value / CUSTOMER_HISTORY_PAGE_SIZE)))
watch(() => props.customerId, () => { page.value = 1 })

// The employee's name; an empty one is nobody.
const person = (side: TrackedChange['old']) => (side === '' ? t('customers.noOwner') : String(side))
const change = (value: TrackedChange) => t('customers.history.change', { from: person(value.old), to: person(value.new) })
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('customers.history.title')" data-testid="customer-owner-history">
    <SharedPageState :loading="query.isPending.value" :error="query.data.value ? null : query.error.value" @retry="query.refetch()">
      <p v-if="!rows.length" class="text-sm text-muted">{{ t('customers.history.empty') }}</p>
      <ul v-else class="divide-y divide-default">
        <li v-for="row in rows" :key="row.id" class="grid gap-1 py-3 first:pt-0 last:pb-0" :data-testid="`customer-owner-history-${row.id}`">
          <div class="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
            <span v-for="item in row.changes" :key="item.field" class="font-semibold text-highlighted">{{ change(item) }}</span>
            <bdi dir="ltr" class="ms-auto text-xs tabular-nums text-muted">{{ formatDateTime(row.at) }}</bdi>
          </div>
          <p class="text-sm text-muted">{{ row.author?.name ?? t('customers.history.unknownAuthor') }}</p>
        </li>
      </ul>
    </SharedPageState>
    <SharedListFooter v-if="pages > 1" class="mt-3" :count-label="t('customers.history.footer', { shown: rows.length, total }, total)" :page="page" :pages="pages" :disabled="!hydrated || query.isFetching.value" @update:page="value => { page = value }" />
  </SharedRecordSection>
</template>

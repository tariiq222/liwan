<script setup lang="ts">
import { AUDIT_PAGE_SIZE } from '@liwan/commercial-contracts'
import { auditActorLabel } from '@/utils/vendorAudit'
import { changeRows, processReasonKey, processReasonShown, processStepKey, replacementInvoiceOf } from '@/utils/vendorProcessLog'
import { formatBusinessDateTime } from '@/utils/vendorTime'
import { useReceiptDownload } from '@/composables/useReceiptDownload'
import { useVendorSubscriptions } from '@/composables/useVendorSubscriptions'

// The steps of one customer's payments, newest first, 25 a page. The page number lives in the URL (`?page=`), so refresh and back keep it.
const props = defineProps<{ customerId: string }>()
const { t, te, locale } = useI18n(); const route = useRoute(); const router = useRouter(); const api = useVendorSubscriptions()
const receipts = useReceiptDownload()
const page = computed(() => Math.max(1, Number(route.query.page ?? 1) || 1))
const { data, error, pending, refresh } = await useAsyncData(() => `vendor:process-log:${props.customerId}:${page.value}`, () => api.processLog(props.customerId, page.value), { watch: [page] })
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / AUDIT_PAGE_SIZE)))
const goTo = (value: number) => router.replace({ path: route.path, query: { ...route.query, page: value > 1 ? String(value) : undefined } })
const rowsOf = (item: { step: Parameters<typeof processStepKey>[0]; changes: Parameters<typeof changeRows>[0] }) => changeRows(item.changes, locale.value, t, te, item.step)
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('vendor.processLog.title')" :description="t('vendor.processLog.hint')" data-testid="process-log">
    <SharedPageState :loading="pending && !data" :error="error" :empty="!pending && !error && !data?.items.length" :empty-text="t('vendor.processLog.empty')" empty-icon="i-lucide-list-checks" @retry="refresh">
      <ol class="divide-y divide-default">
        <li v-for="item in data?.items" :key="item.id" class="space-y-2 py-4" data-testid="process-step">
          <div class="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
            <h3 class="font-medium">{{ t(processStepKey(item.step)) }}</h3>
            <time :datetime="item.created_at" class="text-sm text-muted tabular-nums">{{ formatBusinessDateTime(item.created_at) }}</time>
          </div>
          <p class="text-sm text-muted">{{ t('vendor.processLog.by', { name: auditActorLabel(item, t) }) }}<template v-if="processReasonShown(item)"> · {{ t('vendor.processLog.reason', { reason: t(processReasonKey(item.reason_code)) }) }}</template></p>
          <dl v-if="rowsOf(item).length" class="flex flex-wrap gap-x-6 gap-y-1 text-sm">
            <div v-for="row in rowsOf(item)" :key="row.field" class="flex flex-wrap gap-x-2"><dt class="text-muted">{{ t(row.labelKey) }}</dt><dd class="tabular-nums"><bdi>{{ row.text }}</bdi></dd></div>
          </dl>
          <div class="flex flex-wrap items-center gap-3 text-sm">
            <NuxtLink v-if="item.invoice_id" :to="{ path: `/invoices/${encodeURIComponent(item.invoice_id)}`, query: { returnTo: route.fullPath } }" class="text-primary hover:underline" data-testid="process-invoice-link">{{ t('vendor.processLog.invoice') }}</NuxtLink>
            <NuxtLink v-if="replacementInvoiceOf(item)" :to="{ path: `/invoices/${encodeURIComponent(replacementInvoiceOf(item)!)}`, query: { returnTo: route.fullPath } }" class="text-primary hover:underline" data-testid="process-replacement-link">{{ t('vendor.processLog.replacement') }}</NuxtLink>
            <UButton v-if="item.receipt_id" type="button" color="neutral" variant="link" size="sm" icon="i-lucide-download" class="p-0" :loading="receipts.busyId.value === item.receipt_id" :disabled="receipts.busyId.value !== null" data-testid="process-receipt" @click="receipts.download(item.receipt_id)">{{ t('vendor.processLog.receipt') }}</UButton>
          </div>
        </li>
      </ol>
      <p v-if="receipts.failureKey.value" role="alert" class="mt-2 text-sm text-error" data-testid="process-receipt-failure">{{ t(receipts.failureKey.value) }}</p>
      <SharedPagination class="mt-4" :page="page" :pages="pages" @update:page="goTo" />
    </SharedPageState>
  </SharedRecordSection>
</template>

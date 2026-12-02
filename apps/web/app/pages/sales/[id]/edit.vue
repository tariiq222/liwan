<script setup lang="ts">
import { ApiError } from '@/composables/useApi'
import { recordParentTo } from '@/utils/recordListOrigin'
import SalesOrderForm from '@/components/sales/SalesOrderForm.vue'
import { useSalesOrder } from '@/composables/sales/useSalesOrders'

const route = useRoute()
const sourcePaths = useRecordListPaths(['/sales'])
const { t } = useI18n()
const { can } = useAccess()
const canManage = computed(() => can('sales.quotations.manage'))
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const query = useSalesOrder(computed(() => canManage.value && validId.value ? id.value : null))
const order = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('sales.errors.notFound'))))
// Child pages always return to their current record; the list's referrer is carried as listOrigin.
const backTo = computed(() => validId.value
  ? recordParentTo(`/sales/${id.value}`, {
      ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
    }, sourcePaths.value, route.hash)
  : '/sales')
// DESIGN.md section 5: a saved form is not sent again through Back, so the record replaces the editor in the history.
function saved() { void navigateTo(backTo.value, { replace: true }) }
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('sales.edit')" :back-to="backTo" />
    <SharedForbiddenState v-if="!canManage" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="pageError" :empty="!order" @retry="query.refetch()">
      <SharedEmptyState v-if="order && !order.actions.edit" bordered :title="t('sales.record.notEditable')">
        <template #action>
          <UButton color="neutral" variant="outline" :to="backTo" :label="t('sales.record.backToRecord')" />
        </template>
      </SharedEmptyState>
      <SalesOrderForm v-else-if="order" :order="order" :back-to="backTo" @saved="saved" />
    </SharedPageState>
  </SharedPageContainer>
</template>

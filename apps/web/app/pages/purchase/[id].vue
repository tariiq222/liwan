<script setup lang="ts">
import type { PurchaseOrderActions } from '@liwan/contracts'
import { PURCHASE_LIMITS } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { STATUS_COLOR } from '@liwan/ui/app/utils/statusTone'
import { owningListBack, recordChildTo } from '@/utils/recordListOrigin'
import { normalizedPath } from '@/utils/routePath'
import { saveErrorMessage } from '@/utils/formFeedback'
import { ApiError } from '@/composables/useApi'
import PurchaseOrderDetails from '@/components/purchase/PurchaseOrderDetails.vue'
import PurchaseOrderLinesPanel from '@/components/purchase/PurchaseOrderLinesPanel.vue'
import PurchaseReceivePanel from '@/components/purchase/PurchaseReceivePanel.vue'
import { PURCHASE_BILLING_TONE, PURCHASE_RECEIPT_TONE, PURCHASE_STATE_TONE } from '@/components/purchase/purchaseStatus'
import { purchaseRefusalKey } from '@/composables/purchase/purchaseErrors'
import { usePurchasePdf } from '@/composables/purchase/usePurchasePdf'
import { useRejectPurchaseOrder, usePurchaseOrder, usePurchaseTransition, type PurchaseTransition } from '@/composables/purchase/usePurchaseOrders'

// A purchase order. The buttons are exactly what the server says the caller may do now (`order.actions`); the receipt and the
// rejection open inline on this page, and cancelling asks first. Nothing here decides a right from the capabilities.
const route = useRoute()
const sourcePaths = useRecordListPaths(['/purchase'])
const { t, locale } = useI18n()
const hydrated = useHydrated()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
// A trailing slash still names the record, not a child page.
const isDetail = computed(() => normalizedPath(route.path) === `/purchase/${route.params.id}`)
const query = usePurchaseOrder(computed(() => isDetail.value && validId.value ? id.value : null))
const order = computed(() => query.data.value)
// Invalid ids have no record to load and use the same not-found state as an unknown positive id.
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))

const { mutateAsync: transition, isPending: moving, variables: moveArgs } = usePurchaseTransition()
const { mutateAsync: rejectOrder, isPending: rejecting } = useRejectPurchaseOrder()
const pdf = usePurchasePdf()
const busy = computed(() => !hydrated.value || moving.value || rejecting.value || pdf.isPending.value)
const actionError = ref<unknown>(null)
const actionMessage = computed(() => {
  const key = purchaseRefusalKey(actionError.value)
  return key ? t(key) : saveErrorMessage(actionError.value, t('errors.generic'), t('errors.saveUncertain'))
})
// One inline panel at a time: the receipt, the rejection with its comment, or the question before cancelling.
const open = ref<'receive' | 'reject' | 'cancel' | null>(null)
const rejectComment = ref('')
const toggle = (panel: 'receive' | 'reject' | 'cancel') => { open.value = open.value === panel ? null : panel }
function closePanels() { open.value = null; rejectComment.value = '' }
// Another record or another revision starts without the previous attempt's refusal or open panel.
watch(id, () => { actionError.value = null; closePanels() })
watch(() => order.value?.actions, (actions) => {
  if (open.value && !actions?.[open.value]) closePanels()
})

async function move(name: PurchaseTransition) {
  if (!order.value || busy.value) return
  actionError.value = null
  try {
    await transition({ id: order.value.id, transition: name, revision: order.value.revision })
    closePanels()
  } catch (failure) { actionError.value = failure }
}
async function reject() {
  if (!order.value || busy.value || !rejectComment.value.trim()) return
  actionError.value = null
  try {
    await rejectOrder({ id: order.value.id, revision: order.value.revision, comment: rejectComment.value.trim() })
    closePanels()
  } catch (failure) { actionError.value = failure }
}
async function downloadPdf() {
  if (!order.value || busy.value) return
  actionError.value = null
  try { await pdf.mutateAsync({ id: order.value.id, locale: locale.value }) }
  // A download saves nothing, so a lost answer is not an unconfirmed save.
  catch (failure) { actionError.value = (failure as { status?: number }).status === 0 ? {} : failure }
}

type Move = { name: keyof PurchaseOrderActions; label: string; icon: `i-lucide-${string}`; run?: () => void }
// The order a button may be the page's main one: confirming is the buyer's next step, then deciding, then sending, receiving, editing.
const PRIMARY_ORDER: (keyof PurchaseOrderActions)[] = ['confirm', 'approve', 'submit_approval', 'receive', 'edit']
const editTo = computed(() => recordChildTo(`/purchase/${id.value}/edit`, route.query, sourcePaths.value, route.hash))
const moves = computed<Move[]>(() => ([
  { name: 'confirm', label: 'confirm', icon: 'i-lucide-check', run: () => { void move('confirm') } },
  { name: 'approve', label: 'approve', icon: 'i-lucide-circle-check', run: () => { void move('approve') } },
  { name: 'submit_approval', label: 'submitApproval', icon: 'i-lucide-send', run: () => { void move('submit_approval') } },
  { name: 'receive', label: 'receive', icon: 'i-lucide-package-check', run: () => toggle('receive') },
  { name: 'edit', label: 'edit', icon: 'i-lucide-pencil' },
  { name: 'reject', label: 'reject', icon: 'i-lucide-circle-x', run: () => toggle('reject') },
  { name: 'withdraw_approval', label: 'withdrawApproval', icon: 'i-lucide-undo-2', run: () => { void move('withdraw_approval') } },
  { name: 'cancel', label: 'cancel', icon: 'i-lucide-x', run: () => toggle('cancel') },
] satisfies Move[]).filter(item => order.value?.actions[item.name]))
const primary = computed(() => PRIMARY_ORDER.map(name => moves.value.find(item => item.name === name)).find(Boolean) ?? null)
const pendingMove = (name: PurchaseTransition) => moving.value && moveArgs.value?.transition === name
const secondaryActions = computed<RowAction[]>(() => {
  const current = order.value
  if (!current) return []
  const items: RowAction[] = moves.value.filter(item => item.name !== primary.value?.name).map(item => ({
    label: t(`purchase.actions.${item.label}`),
    icon: item.icon,
    destructive: item.name === 'cancel' || item.name === 'reject',
    disabled: busy.value,
    ...(item.name === 'edit' ? { to: editTo.value } : { onSelect: item.run }),
  }))
  items.push({ label: t('purchase.actions.pdf'), icon: 'i-lucide-download', disabled: busy.value, onSelect: () => { void downloadPdf() } })
  return items
})

const headerTags = computed<PageHeaderTag[]>(() => {
  const current = order.value
  if (!current) return []
  const tags: PageHeaderTag[] = [{ label: t(`purchase.state.${current.state}`), tone: STATUS_COLOR[PURCHASE_STATE_TONE[current.state]] }]
  if (current.state === 'confirmed') {
    tags.push({ label: t(`purchase.receiptStatus.${current.receipt_status}`), tone: STATUS_COLOR[PURCHASE_RECEIPT_TONE[current.receipt_status]] })
    tags.push({ label: t(`purchase.billingStatus.${current.billing_status}`), tone: STATUS_COLOR[PURCHASE_BILLING_TONE[current.billing_status]] })
  }
  return tags
})
</script>

<template>
  <SharedRecordPage
    v-if="isDetail"
    :keep-content="!!order"
    :title="order?.number || t('purchase.recordTitle')"
    :tags="headerTags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="order" #actions>
      <UButton
        v-if="primary && primary.name === 'edit'"
        color="primary"
        variant="solid"
        icon="i-lucide-pencil"
        :disabled="busy"
        :to="editTo"
        :label="t('purchase.actions.edit')"
        data-testid="purchase-edit"
        @click="!hydrated && $event.preventDefault()"
      />
      <UButton
        v-else-if="primary"
        color="primary"
        variant="solid"
        :icon="primary.icon"
        :label="t(`purchase.actions.${primary.label}`)"
        :loading="pendingMove(primary.name as PurchaseTransition)"
        :disabled="busy"
        :data-testid="`purchase-${primary.name}`"
        @click="primary.run?.()"
      />
      <SharedRowActions :actions="secondaryActions" :label="t('app.actions')" :disabled="busy" />
    </template>
    <UAlert v-if="actionError" role="alert" color="error" variant="subtle" :title="t('purchase.record.actionError')" :description="actionMessage" data-testid="purchase-action-error" />
    <SharedInlineConfirm
      v-if="order && open === 'cancel'"
      color="error"
      :title="t('purchase.record.cancelConfirm', { number: order.number })"
      :description="t('purchase.record.cancelHint')"
      :confirm-label="t('purchase.record.cancelConfirmAction')"
      :cancel-label="t('purchase.record.confirmKeep')"
      :pending="pendingMove('cancel')"
      @confirm="move('cancel')"
      @cancel="open = null"
    />
    <SharedInlineConfirm
      v-if="order && open === 'reject'"
      color="error"
      :title="t('purchase.reject.title', { number: order.number })"
      :description="t('purchase.reject.hint')"
      :confirm-label="t('purchase.reject.confirm')"
      :cancel-label="t('purchase.record.confirmKeep')"
      :pending="rejecting"
      :disabled="!rejectComment.trim()"
      @confirm="reject"
      @cancel="closePanels"
    >
      <UFormField :label="t('purchase.reject.comment')" required>
        <UTextarea v-model="rejectComment" class="w-full" :rows="3" autoresize :maxlength="PURCHASE_LIMITS.comment" :disabled="busy" data-testid="purchase-reject-comment" />
      </UFormField>
    </SharedInlineConfirm>
    <PurchaseReceivePanel v-if="order && open === 'receive' && order.actions.receive" :key="order.revision" :order="order" @done="closePanels" @cancel="open = null" />
    <PurchaseOrderLinesPanel v-if="order" :order="order" />
    <template v-if="order" #aside>
      <PurchaseOrderDetails :order="order" />
    </template>
  </SharedRecordPage>
  <NuxtPage v-else />
</template>

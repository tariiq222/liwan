<script setup lang="ts">
import type { SalesOrder, SalesOrderInvoice } from '@liwan/contracts'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import { STATUS_COLOR } from '@liwan/ui/app/utils/statusTone'
import { owningListBack, recordChildTo } from '@/utils/recordListOrigin'
import { normalizedPath } from '@/utils/routePath'
import { saveErrorMessage } from '@/utils/formFeedback'
import { salesInvoicePath } from '@/utils/salesInvoicing'
import { ApiError } from '@/composables/useApi'
import SalesCustomerAnswer from '@/components/sales/SalesCustomerAnswer.vue'
import SalesOrderAssign from '@/components/sales/SalesOrderAssign.vue'
import SalesOrderDelivery from '@/components/sales/SalesOrderDelivery.vue'
import SalesOrderDetails from '@/components/sales/SalesOrderDetails.vue'
import SalesOrderInvoiceForm from '@/components/sales/SalesOrderInvoiceForm.vue'
import SalesOrderInvoicing from '@/components/sales/SalesOrderInvoicing.vue'
import SalesOrderLinesPanel from '@/components/sales/SalesOrderLinesPanel.vue'
import SalesOrderOpportunity from '@/components/sales/SalesOrderOpportunity.vue'
import SalesOrderPayment from '@/components/sales/SalesOrderPayment.vue'
import SalesOrderRefund from '@/components/sales/SalesOrderRefund.vue'
import SalesOrderSubscription from '@/components/sales/SalesOrderSubscription.vue'
import SalesOrderSubscriptionForm from '@/components/sales/SalesOrderSubscriptionForm.vue'
import { SALES_STATE_TONE } from '@/components/sales/salesStatus'
import { salesRefusalKey } from '@/composables/sales/salesErrors'
import { useDuplicateSalesOrder, useSalesOrder, useSalesTransition, useShareSalesOrderLink, type SalesTransition } from '@/composables/sales/useSalesOrders'
import { useSalesSubscriptionTerms } from '@/composables/sales/useSalesSubscriptionTerms'

// A quotation or order. The buttons are exactly what the server says the caller may do now (`order.actions`); an online
// order has none and says where it is managed.
const route = useRoute()
const sourcePaths = useRecordListPaths(['/sales'])
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const toast = useToast()
const hydrated = useHydrated()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
// A trailing slash still names the record, not a child page.
const isDetail = computed(() => normalizedPath(route.path) === `/sales/${route.params.id}`)
const query = useSalesOrder(computed(() => isDetail.value && validId.value ? id.value : null))
const order = computed(() => query.data.value)
// Invalid ids have no record to load and use the same not-found state as an unknown positive id.
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))

const { mutateAsync: transition, isPending: moving, variables: moveArgs } = useSalesTransition()
const { mutateAsync: duplicate, isPending: duplicating } = useDuplicateSalesOrder()
const { mutateAsync: requestShareLink, isPending: sharingLink } = useShareSalesOrderLink()
const busy = computed(() => !hydrated.value || moving.value || duplicating.value || sharingLink.value)
const shareUrl = ref<string | null>(null)
const shareCopied = ref(false)
function clearShareLink() {
  shareUrl.value = null
  shareCopied.value = false
}
watch(id, clearShareLink)
watch(() => order.value?.state, (state, previous) => {
  if (state === 'cancelled' || (state === 'draft' && previous !== undefined && previous !== 'draft')) clearShareLink()
})
const canShareLink = computed(() => {
  const current = order.value
  if (me.value?.platform?.is_demo || !current || current.source !== 'staff' || current.state === 'cancelled' || current.support_refused) return false
  if (!can('sales.quotations.manage')) return false
  return can('sales.documents.assign') || current.salesperson?.user_id === me.value?.id
})
watch(canShareLink, allowed => {
  if (!allowed) clearShareLink()
})
const actionError = ref<unknown>(null)
// The non-blocking warning of a successful confirmation in warn mode; it belongs to this attempt only and is never
// read from the record (GET/list responses carry no warnings).
const creditWarning = ref(false)
const actionMessage = computed(() => {
  const key = salesRefusalKey(actionError.value)
  return key ? t(key) : saveErrorMessage(actionError.value, t('errors.generic'), t('errors.saveUncertain'))
})
// One inline question at a time: cancelling, or sending a quotation again (which clears the customer's earlier answer).
const confirming = ref<'cancel' | 'resend' | null>(null)
const confirmation = computed(() => {
  const current = order.value
  if (!current || !confirming.value) return null
  if (confirming.value === 'cancel') return { move: 'cancel', color: 'error', title: t('sales.record.cancelConfirm', { number: current.number }), description: t('sales.record.cancelHint'), action: t('sales.record.cancelConfirmAction') } as const
  return { move: 'send', color: 'warning', title: t('sales.record.resendConfirm', { number: current.number }), description: t(current.customer_answer?.answer ? 'sales.record.resendAnsweredHint' : 'sales.record.resendHint'), action: t('sales.record.resendConfirmAction') } as const
})
const toggleConfirm = (kind: 'cancel' | 'resend') => { confirming.value = confirming.value === kind ? null : kind }
// A new attempt, another record or another session starts without the previous confirmation's warning or refusal.
watch(id, () => { creditWarning.value = false; actionError.value = null })
watch(() => me.value ? `${me.value.company.id}:${me.value.id}` : null, (identity, previous) => {
  if (previous && identity !== previous) {
    creditWarning.value = false
    actionError.value = null
  }
})
const assigning = ref(false)
// Subscription terms on this quotation (liwan_sales_subscriptions); fetched only with both read rights and features on.
const canReadSubscription = computed(() => can('sales.read') && can('subscriptions.read'))
const canManageSubscription = computed(() => can('sales.quotations.manage') && can('subscriptions.manage'))
const subscriptionQuery = useSalesSubscriptionTerms(computed(() => isDetail.value && validId.value ? id.value : null), canReadSubscription)
const subscriptionData = computed(() => subscriptionQuery.data.value ?? null)
// A closed bridge reads as null; anything else that fails leaves nothing to show or to overwrite.
const subscriptionError = computed(() => canReadSubscription.value && !subscriptionData.value ? subscriptionQuery.error.value : null)
const canEditSubscription = computed(() => Boolean(subscriptionData.value && order.value?.actions.edit && canManageSubscription.value))
const subscriptionFormOpen = ref(false)
watch(id, () => { subscriptionFormOpen.value = false })
watch(canEditSubscription, allowed => { if (!allowed) subscriptionFormOpen.value = false })
const subscriptionDraftHint = computed(() => Boolean(subscriptionData.value?.terms && !subscriptionData.value.subscription && canManageSubscription.value && !order.value?.actions.edit))
// The refund form opens from the record's actions while the server says a refund may be recorded.
const refunding = ref(false)
const canRefund = computed(() => !!order.value?.payment?.can_refund)
// The invoice form opens from the record's actions while the server says an invoice may be made (the bridge to Finance), and
// the invoice it made is named under the actions until the page is left or the next one is made. The form stays mounted
// until it reports the answer, which already says nothing more may be invoiced.
const invoicing = computed(() => order.value?.invoicing ?? null)
const canInvoice = computed(() => !!invoicing.value && (invoicing.value.can_invoice || invoicing.value.can_down_payment))
const invoiceOpen = ref(false)
const madeInvoice = ref<SalesOrderInvoice | null>(null)
const madeInvoiceTo = computed(() => madeInvoice.value ? { path: salesInvoicePath(madeInvoice.value.kind, madeInvoice.value.id), query: { returnTo: `/sales/${id.value}` } } : null)
function invoiceMade(saved: SalesOrder) {
  invoiceOpen.value = false
  madeInvoice.value = saved.invoicing?.invoices[0] ?? null
}
function toggleInvoice() {
  madeInvoice.value = null
  invoiceOpen.value = !invoiceOpen.value
}
// Why a confirmed order that is not locked offers no cancel, as the server decides: a posted invoice is credited in finance
// first, a draft invoice is cancelled with the order only by someone who manages invoices, and goods already delivered stay
// delivered (the Inventory bridge).
const cancelBlock = computed<'posted' | 'draft' | 'delivered' | null>(() => {
  if (order.value?.state !== 'confirmed' || order.value.locked || order.value.actions.cancel) return null
  const live = (invoicing.value?.invoices ?? []).filter(invoice => invoice.state !== 'cancel')
  if (live.some(invoice => invoice.state === 'posted')) return 'posted'
  if (live.length) return 'draft'
  return order.value.delivery?.status === 'partial' || order.value.delivery?.status === 'delivered' ? 'delivered' : null
})
const cancelBlockKey = { posted: 'sales.invoicing.cancelBlocked', draft: 'sales.invoicing.cancelBlockedDraft', delivered: 'sales.delivery.cancelBlocked' } as const

async function move(name: SalesTransition) {
  if (!order.value || busy.value) return
  actionError.value = null
  creditWarning.value = false
  try {
    const saved = await transition({ id: order.value.id, transition: name })
    confirming.value = null
    if (name === 'confirm' && saved.warnings.includes('credit_limit_exceeded')) creditWarning.value = true
    if (name === 'cancel' || name === 'reopen') clearShareLink()
  } catch (failure) { actionError.value = failure }
}
// The first send is one click; sending again asks first, because the server clears the customer's earlier answer.
const send = () => order.value?.state === 'sent' ? toggleConfirm('resend') : move('send')
async function copy() {
  if (!order.value || busy.value) return
  actionError.value = null
  creditWarning.value = false
  try {
    const created = await duplicate(order.value.id)
    // The copy keeps the way back to the same list.
    await navigateTo({ path: `/sales/${created.id}`, query: route.query })
  } catch (failure) { actionError.value = failure }
}

async function copyShareText(url: string) {
  try {
    await navigator.clipboard.writeText(url)
    shareCopied.value = true
    toast.add({ title: t('sales.shareLink.copied'), description: t('sales.shareLink.copiedHint'), color: 'success' })
  } catch {
    shareCopied.value = false
    toast.add({ title: t('sales.shareLink.copyFailed'), color: 'warning' })
  }
}

async function copyShareLink() {
  if (!order.value || busy.value) return
  actionError.value = null
  creditWarning.value = false
  try {
    const { path } = await requestShareLink(order.value.id)
    const fullUrl = `${window.location.origin}${path}`
    shareUrl.value = fullUrl
    await copyShareText(fullUrl)
  } catch (failure) { actionError.value = failure }
}

const moveButtons = computed(() => {
  const actions = order.value?.actions
  if (!actions) return []
  // A draft is sent first; once it is sent, or cannot be, confirming is the main step.
  const sendFirst = !me.value?.platform?.is_demo && actions.send && order.value?.state === 'draft'
  const buttons: { name: SalesTransition; label: string; icon: `i-lucide-${string}`; primary?: boolean }[] = [
    { name: 'send', label: order.value?.state === 'draft' ? 'send' : 'sendAgain', icon: 'i-lucide-send', primary: sendFirst },
    { name: 'confirm', label: 'confirm', icon: 'i-lucide-check', primary: !sendFirst },
    // A sent quotation goes back to a draft; a cancelled document is reopened as the main recovery step.
    { name: 'reopen', label: order.value?.state === 'sent' ? 'backToDraft' : 'reopen', icon: 'i-lucide-rotate-ccw', primary: order.value?.state === 'cancelled' },
    { name: 'lock', label: 'lock', icon: 'i-lucide-lock' },
    { name: 'unlock', label: 'unlock', icon: 'i-lucide-lock-open' },
  ]
  return buttons.filter(button => actions[button.name] && !(me.value?.platform?.is_demo && button.name === 'send'))
})
const editTo = computed(() => recordChildTo(`/sales/${id.value}/edit`, route.query, sourcePaths.value, route.hash))
const primaryMove = computed(() => moveButtons.value.find(button => button.primary) ?? null)
const editIsPrimary = computed(() => Boolean(order.value?.actions.edit && !primaryMove.value))
const invoiceIsPrimary = computed(() => Boolean(canInvoice.value && !primaryMove.value && !editIsPrimary.value))

const secondaryActions = computed<RowAction[]>(() => {
  const current = order.value
  if (!current) return []
  const items: RowAction[] = []
  if (current.actions.edit && !editIsPrimary.value) {
    items.push({ label: t('app.edit'), icon: 'i-lucide-pencil', to: editTo.value })
  }
  for (const button of moveButtons.value) {
    if (button.name === primaryMove.value?.name) continue
    items.push({
      label: t(`sales.actions.${button.label}`),
      icon: button.icon,
      disabled: busy.value,
      onSelect: () => { void (button.name === 'send' ? send() : move(button.name)) },
    })
  }
  if (current.actions.assign) {
    items.push({ label: t('sales.actions.assign'), icon: 'i-lucide-user-round-cog', onSelect: () => { assigning.value = !assigning.value } })
  }
  if (canEditSubscription.value) {
    items.push({ label: t('sales.subscription.open'), icon: 'i-lucide-repeat', onSelect: () => { subscriptionFormOpen.value = !subscriptionFormOpen.value } })
  }
  if (canInvoice.value && !invoiceIsPrimary.value) {
    items.push({ label: t('sales.invoicing.open'), icon: 'i-lucide-receipt', onSelect: toggleInvoice })
  }
  if (current.payment?.can_refund) {
    items.push({ label: t('sales.refund.open'), icon: 'i-lucide-hand-coins', onSelect: () => { refunding.value = !refunding.value } })
  }
  if (canShareLink.value) {
    items.push({
      label: t('sales.actions.shareLink'),
      icon: 'i-lucide-link',
      disabled: busy.value,
      onSelect: () => { void copyShareLink() },
    })
  }
  if (current.source === 'staff') {
    items.push({
      label: t('sales.actions.pdf'),
      icon: 'i-lucide-download',
      onSelect: () => { window.location.assign(`/api/v1/sales/orders/${current.id}/pdf`) },
    })
  }
  if (current.actions.duplicate) {
    items.push({ label: t('sales.actions.duplicate'), icon: 'i-lucide-copy', disabled: busy.value, onSelect: () => { void copy() } })
  }
  if (current.actions.cancel) {
    items.push({ label: t('sales.actions.cancel'), icon: 'i-lucide-x', destructive: true, disabled: busy.value, onSelect: () => toggleConfirm('cancel') })
  }
  return items
})
// The tenant does not let an answered quotation be sent again: the send button is gone, and reopening it is the way on.
const sendRefused = computed(() => !!order.value?.resend_refused && order.value.actions.reopen)
const pendingMove = (name: SalesTransition) => moving.value && moveArgs.value?.transition === name

const headerTags = computed<PageHeaderTag[]>(() => {
  if (!order.value) return []
  const tags: PageHeaderTag[] = [{ label: t(`sales.state.${order.value.state}`), tone: STATUS_COLOR[SALES_STATE_TONE[order.value.state]] }]
  if (order.value.expired) tags.push({ label: t('sales.expired'), tone: STATUS_COLOR.warning })
  if (order.value.locked) tags.push({ label: t('sales.record.locked'), kind: 'category', icon: 'i-lucide-lock' })
  if (order.value.source === 'online') tags.push({ label: t('sales.source.online'), kind: 'category', icon: 'i-lucide-globe' })
  return tags
})
</script>

<template>
  <SharedRecordPage
    v-if="isDetail"
    :keep-content="!!order"
    :title="order?.number || t('sales.recordTitle')"
    :tags="headerTags"
    :back-to="backTo"
    :loading="query.isLoading.value"
    :error="pageError"
    @retry="query.refetch"
  >
    <template v-if="order" #actions>
      <UButton
        v-if="primaryMove"
        color="primary"
        variant="solid"
        :icon="primaryMove.icon"
        :label="t(`sales.actions.${primaryMove.label}`)"
        :loading="pendingMove(primaryMove.name)"
        :disabled="busy"
        :data-testid="`sales-${primaryMove.name}`"
        @click="primaryMove.name === 'send' ? send() : move(primaryMove.name)"
      />
      <UButton
        v-else-if="editIsPrimary"
        color="primary"
        variant="solid"
        icon="i-lucide-pencil"
        :disabled="busy"
        :to="editTo"
        :label="t('app.edit')"
        data-testid="sales-edit"
        @click="!hydrated && $event.preventDefault()"
      />
      <UButton
        v-else-if="invoiceIsPrimary"
        color="primary"
        variant="solid"
        icon="i-lucide-receipt"
        :label="t('sales.invoicing.open')"
        :disabled="busy"
        data-testid="sales-invoice-open"
        @click="toggleInvoice"
      />
      <SharedRowActions
        v-if="secondaryActions.length"
        :actions="secondaryActions"
        :label="t('app.actions')"
        :disabled="busy"
      />
    </template>
    <UAlert v-if="order?.source === 'online'" color="info" variant="subtle" icon="i-lucide-globe" :title="t('sales.record.onlineTitle')" :description="t('sales.record.online')" data-testid="sales-online" />
    <UAlert v-if="sendRefused" color="info" variant="subtle" icon="i-lucide-info" :title="t('sales.record.sendRefused')" data-testid="sales-send-refused" />
    <UAlert v-if="order?.support_refused" color="info" variant="subtle" icon="i-lucide-info" :title="t('sales.record.supportRefused')" data-testid="sales-support-refused" />
    <UAlert v-if="creditWarning" role="status" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('sales.record.creditWarningTitle')" :description="t('sales.record.creditWarningBody')" data-testid="sales-credit-warning" />
    <UAlert v-if="actionError" role="alert" color="error" variant="subtle" :title="t('sales.record.actionError')" :description="actionMessage" data-testid="sales-action-error" />
    <SharedInlineConfirm
      v-if="confirmation"
      :color="confirmation.color"
      :title="confirmation.title"
      :description="confirmation.description"
      :confirm-label="confirmation.action"
      :cancel-label="t('sales.record.confirmKeep')"
      :pending="pendingMove(confirmation.move)"
      @confirm="move(confirmation.move)"
      @cancel="confirming = null"
    />
    <SalesOrderAssign v-if="order && assigning && order.actions.assign" :order="order" @done="assigning = false" />
    <SalesOrderRefund v-if="order?.payment && refunding && canRefund" :order="order" :payment="order.payment" @done="refunding = false" />
    <SalesOrderInvoiceForm v-if="order && invoicing && invoiceOpen" :order="order" :invoicing="invoicing" @done="invoiceMade" @cancel="invoiceOpen = false" />
    <SalesOrderSubscriptionForm v-if="order && subscriptionFormOpen && canEditSubscription" :order-id="order.id" :terms="subscriptionData?.terms ?? null" @done="subscriptionFormOpen = false" @cancel="subscriptionFormOpen = false" />
    <UAlert v-if="madeInvoiceTo" role="status" color="success" variant="subtle" icon="i-lucide-receipt" :title="t('sales.invoicing.created.title')" :description="t('sales.invoicing.created.body')" data-testid="sales-invoice-created">
      <template #actions>
        <UButton color="neutral" variant="outline" size="sm" :to="madeInvoiceTo" :label="t('sales.invoicing.openInvoice')" data-testid="sales-invoice-created-link" />
      </template>
    </UAlert>
    <UAlert v-if="cancelBlock" role="status" color="info" variant="subtle" icon="i-lucide-info" :title="t(cancelBlockKey[cancelBlock])" data-testid="sales-cancel-blocked" />
    <SalesOrderLinesPanel v-if="order" :order="order" />
    <SharedRecordSection v-if="order && subscriptionError" variant="panel" :title="t('sales.subscription.title')" data-testid="sales-subscription-error">
      <SharedPageState :error="subscriptionError" @retry="subscriptionQuery.refetch()" />
    </SharedRecordSection>
    <SalesOrderSubscription v-if="order && subscriptionData?.terms" :terms="subscriptionData.terms" :problem="subscriptionData.problem" :subscription="subscriptionData.subscription" :return-to-draft-hint="subscriptionDraftHint" />
    <SalesOrderInvoicing v-if="order && invoicing && (order.state === 'confirmed' || invoicing.invoices.length)" :invoicing="invoicing" :currency="order.currency.name" :order-id="order.id" :online="order.source === 'online'" />
    <SalesOrderDelivery v-if="order?.delivery" :delivery="order.delivery" :order-id="order.id" />
    <template v-if="order" #aside>
      <SharedRecordSection v-if="shareUrl" variant="panel" :title="t('sales.shareLink.title')" data-testid="sales-share-link-panel">
        <template #actions>
          <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-copy" :disabled="!hydrated" :label="t('sales.shareLink.copy')" data-testid="sales-share-link-copy" @click="copyShareText(shareUrl)" />
        </template>
        <p class="text-sm text-muted">{{ t('sales.shareLink.copiedHint') }}</p>
        <UInput :model-value="shareUrl" dir="ltr" readonly class="mt-2 w-full" :aria-label="t('sales.shareLink.title')" data-testid="sales-share-link-url" />
        <p v-if="shareCopied" role="status" class="mt-2 text-xs text-muted" data-testid="sales-share-link-copied">{{ t('sales.shareLink.copied') }}</p>
      </SharedRecordSection>
      <SalesCustomerAnswer v-if="order.customer_answer" :answer="order.customer_answer" />
      <SalesOrderPayment v-if="order.payment && (order.payment.mode !== 'off' || order.payment.amount_received > 0)" :payment="order.payment" />
      <SalesOrderOpportunity v-if="order.opportunity" :opportunity="order.opportunity" />
      <SalesOrderDetails :order="order" />
    </template>
  </SharedRecordPage>
  <NuxtPage v-else />
</template>

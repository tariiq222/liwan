<script setup lang="ts">
import type { Agreement } from '@liwan/commercial-contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { useVendorAgreements } from '@/composables/useVendorAgreements'
import { useDealContext } from '@/composables/useDealContext'
import { useDealForm } from '@/composables/useDealForm'
import { agreementBadge, dealFigures, draftFromTerms, emptyDealDraft } from '@/utils/vendorAgreements'
import { limitWords } from '@/utils/vendorAgreementFlow'
import { formatBusinessDate, formatBusinessDateTime } from '@/utils/vendorTime'
import type { ClientTab } from '@/utils/vendorClients'
definePageMeta({ capability: 'vendor.subscriptions.manage' })
const { t, te } = useI18n(); const route = useRoute(); const { can } = useVendorContext(); const hydrated = useHydrated(); const api = useVendorAgreements(); const billing = useVendorSubscriptions()
const id = computed(() => String(route.params.id))
const agreementId = computed(() => String(route.params.agreementId))
const backTo = computed(() => safeReturnTo(route.query.returnTo, `/customers/${encodeURIComponent(id.value)}?tab=subscription`, ['/customers', '/overview']))
const { data: deal, error: dealError, pending, refresh, release, base } = await useDealContext(id, () => agreementId.value)
const tabTo = (tab: ClientTab) => ({ path: `/customers/${encodeURIComponent(id.value)}`, query: { tab } })
const agreement = computed<Agreement | undefined>(() => deal.value?.agreements.find(a => a.id === agreementId.value))
const error = computed(() => dealError.value ?? (deal.value && !agreement.value ? createError({ statusCode: 404, statusMessage: 'not_found' }) : null))
const isDraft = computed(() => agreement.value?.status === 'draft')
// A customer without a workspace gets one from the deal, which also needs the tenants grant; the control plane refuses it otherwise.
const canWrite = computed(() => can('vendor.subscriptions.manage') && (Boolean(deal.value?.customer.tenant_id) || can('vendor.tenants.manage')))
const stored = () => (agreement.value ? draftFromTerms(agreement.value.terms) : emptyDealDraft())
const form = useDealForm({ initial: stored(), release: () => release.value, base: () => base.value })
const releaseOfTerms = computed(() => deal.value?.releases.find(r => r.id === agreement.value?.terms.catalog_release_id))

// What `flow` says comes next decides the one primary button; the day counts are taken at the moment the data was read.
const flow = computed(() => agreement.value?.flow)
const now = computed(() => deal.value?.loadedAt ?? new Date())
const ownerDecides = computed(() => flow.value?.next === 'approve' && can('vendor.deals.approve'))
/** A draft sent back by mistake can still be approved as it is: the turn stays with the seller, so this is then the second button. */
const approvable = computed(() => ownerDecides.value || (flow.value?.next === 'revise' && agreement.value!.needs_approval && can('vendor.deals.approve')))
/** Nothing to write here, only to decide or to follow: a phone then shows the figures and the decision before the terms. */
const decides = computed(() => !isDraft.value || ownerDecides.value)
/** Once the payment came in, or the subscription ends, no day of payment or start is left to say. */
const amountsOnly = computed(() => ['deliver', 'repair_delivery'].includes(flow.value?.next ?? '') || ['refunded', 'ending'].includes(flow.value?.reason ?? ''))
const reviewsTransfer = computed(() => flow.value?.next === 'review_transfer' && can('vendor.billing.manage'))
const reviewTo = computed(() => ({ path: `/invoices/${encodeURIComponent(flow.value?.invoice_id ?? '')}`, query: { returnTo: route.fullPath } }))
const ownerReason = computed(() => (flow.value?.next === 'approve' && te(`vendor.agreements.waiting.${flow.value.reason}`) ? t(`vendor.agreements.waiting.${flow.value.reason}`) : null))
/** A scheduled agreement that will not start as things stand: the customer uses more, before the renewal day or after it did not start, or the workspace refused it. */
const scheduledNotice = computed(() => {
  if (!flow.value) return null
  const { next, reason, limit, on } = flow.value
  const refused = next === 'withdraw' && reason === 'deferred'
  if (next !== 'fit_usage' && !refused) return null
  const key = `vendor.agreements.scheduled.${refused ? 'refused' : reason === 'above_usage' ? 'aboveUsage' : limit ? 'deferred' : 'deferredUnknown'}`
  return { title: t(`${key}.title`), hint: t(`${key}.hint`, { date: on ? formatBusinessDate(on) : t('app.notAvailable'), ...(limit ? limitWords(limit, t, te) : {}) }) }
})

type Action = 'save' | 'approve' | 'sendBack' | 'issue' | 'withdraw' | 'discard' | 'refund'
const COLOR = { approve: 'primary', sendBack: 'primary', issue: 'primary', withdraw: 'error', discard: 'error', refund: 'error' } as const
const WITH_REASON: readonly Action[] = ['approve', 'sendBack', 'withdraw', 'refund']
/** A deal paid to open a workspace that its setup has not reached: billing may give the money back before its window does, when the server names the day it would. */
const canRefund = computed(() => flow.value?.reason === 'setup_delayed' && Boolean(flow.value.on) && Boolean(flow.value.invoice_id) && can('vendor.billing.manage'))
/** What these decide is the saved draft, so they wait until what was typed is saved. */
const ON_SAVED: readonly Action[] = ['approve', 'sendBack', 'issue']
const busy = ref<Action | null>(null); const opened = ref<Exclude<Action, 'save'> | null>(null); const done = ref<string | null>(null); const merged = ref(false)
const reason = ref(''); const reasonTried = ref(false)
const reasonError = computed(() => (reason.value.trim().length < 3 ? t('vendor.common.reasonRequired') : undefined))
const summary = ref<{ focus: () => void } | null>(null)
const locked = computed(() => !hydrated.value || busy.value !== null || !canWrite.value)
const figures = computed(() => (agreement.value ? dealFigures(agreement.value.terms, base.value?.terms ?? null, deal.value?.subscription ?? null, now.value) : null))
// What issuing does, in the words of its button: a trial starts now, a change that waits is only scheduled, anything else becomes an invoice.
const issueKind = computed(() => (figures.value?.kind === 'trial' ? 'startTrial' : figures.value?.kind === 'renewal' ? 'schedule' : figures.value?.kind === 'trial_change' ? 'applyInTrial' : 'issueInvoice'))
const actionWords = (action: Exclude<Action, 'save'>) => `vendor.agreements.actions.${action === 'issue' ? issueKind.value : action}`
const blocked = computed(() => !hydrated.value || busy.value !== null || (opened.value !== null && ON_SAVED.includes(opened.value) && form.dirty.value))
// One key per draft as it stands: a retry after a lost answer replays the first one. An edit is another draft, so it takes another key.
const issueKey = ref<{ revision: number; key: string } | null>(null)

async function run(action: Action, work: (current: Agreement) => Promise<unknown>, message: string) {
  const current = agreement.value
  if (!hydrated.value || busy.value || !current || !(action === 'approve' ? approvable.value : action === 'sendBack' ? ownerDecides.value : action === 'refund' ? canRefund.value : canWrite.value)) return
  busy.value = action; form.refusal.value = null; done.value = null; merged.value = false
  try {
    await work(current)
    opened.value = null; reason.value = ''; reasonTried.value = false; done.value = message
    await refresh()
    form.rebase(stored(), true)
  } catch (cause) { form.refuse(cause); await nextTick(); summary.value?.focus() } finally { busy.value = null }
}
async function save() {
  form.attempted.value = true
  if (!form.valid()) { await nextTick(); summary.value?.focus(); return }
  await run('save', a => api.update(a.id, { edit_revision: a.edit_revision, terms: form.terms.value! }), t('vendor.agreements.saved'))
}
async function issue() {
  if (form.dirty.value) return
  await run('issue', async (a) => {
    if (issueKey.value?.revision !== a.edit_revision) issueKey.value = { revision: a.edit_revision, key: crypto.randomUUID() }
    await api.issue(a.id, { edit_revision: a.edit_revision, idempotency_key: issueKey.value.key })
    issueKey.value = null
  }, t(`${actionWords('issue')}.done`))
}
const discard = () => run('discard', a => api.discard(a.id, { edit_revision: a.edit_revision }), t('vendor.agreements.actions.discard.done'))
async function withReason(action: 'approve' | 'sendBack' | 'withdraw' | 'refund') {
  reasonTried.value = true
  if (reasonError.value) return
  const text = reason.value.trim()
  // The refund goes through the invoice's own refund request, which returns the money the way the window would.
  if (action === 'refund') return run(action, () => billing.requestRefund(flow.value!.invoice_id!, { reason: text }), t('vendor.agreements.actions.refund.done'))
  await run(action, a => (action === 'withdraw'
    ? api.withdraw(a.id, { edit_revision: a.edit_revision, reason: text })
    : api[action](a.id, { edit_revision: a.edit_revision, digest: a.digest, reason: text })), t(`vendor.agreements.actions.${action}.done`))
}
const confirm = (action: Exclude<Action, 'save'>) => (action === 'issue' ? issue() : action === 'discard' ? discard() : withReason(action))
function open(action: Exclude<Action, 'save'>) { opened.value = action; reason.value = ''; reasonTried.value = false; form.refusal.value = null; done.value = null }
// The agreement moved on: the version of the control plane becomes the stored one the form is compared with, and what was typed here stays in the fields.
async function loadNewer() {
  const typed = form.dirty.value
  await refresh()
  if (error.value) return
  opened.value = null
  form.rebase(stored(), !typed)
  merged.value = typed && isDraft.value
}
function useStored() { form.rebase(stored(), true); merged.value = false }
</script>
<template>
  <SharedRecordPage :title="agreement ? t('vendor.agreements.number', { version: agreement.version }) : t('vendor.agreements.title')" :back-to="backTo" :loading="pending && !deal" :keep-content="Boolean(deal)" :aside-first="decides" :error="error" @retry="refresh">
    <template v-if="agreement && deal" #summary>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2" data-testid="agreement-summary">
        <NuxtLink :to="`/customers/${encodeURIComponent(id)}`" dir="auto" class="font-medium hover:underline">{{ deal.customer.name }}</NuxtLink>
        <SharedStatusBadge :tone="agreementBadge(agreement).tone" :label="t(agreementBadge(agreement).labelKey)" data-testid="agreement-state" />
        <span v-if="agreement.approval && flow?.reason !== 'approved'" class="text-sm text-muted" data-testid="agreement-approval">{{ t('vendor.agreements.approvedBy', { name: agreement.approval.by.display_name, date: formatBusinessDateTime(agreement.approval.at) }) }}</span>
        <VendorAgreementTurn :agreement="agreement" :now="now" class="basis-full" />
      </div>
      <div class="mt-3 grid gap-(--liwan-gap-card) empty:hidden">
        <div role="status" aria-live="polite"><UAlert v-if="done" color="success" variant="subtle" icon="i-lucide-check" :title="done" data-testid="agreement-done" /></div>
        <UAlert v-if="form.alert.value" color="error" variant="subtle" role="alert" :title="form.alert.value" data-testid="agreement-failure">
          <template v-if="form.refusal.value?.movedOn" #actions><UButton color="neutral" variant="outline" size="sm" icon="i-lucide-refresh-cw" :disabled="!hydrated || busy !== null" data-testid="agreement-load-newer" @click="loadNewer">{{ t('vendor.agreements.loadNewer') }}</UButton></template>
        </UAlert>
        <UAlert v-if="merged" color="warning" variant="subtle" icon="i-lucide-git-compare" :title="t('vendor.agreements.newerLoaded')" :description="t('vendor.agreements.newerLoadedHint')" data-testid="agreement-merged">
          <template #actions><UButton color="neutral" variant="outline" size="sm" @click="useStored">{{ t('vendor.agreements.useStored') }}</UButton></template>
        </UAlert>
      </div>
    </template>

    <!-- An agreement in force has no card of its own decisions, so a transfer for its renewal is reviewed from the header. -->
    <template v-if="agreement?.status === 'active' && reviewsTransfer" #actions><UButton icon="i-lucide-file-check" :to="reviewTo" data-testid="agreement-review-transfer">{{ t('vendor.agreements.actions.reviewTransfer') }}</UButton></template>

    <template v-if="agreement && deal" #aside>
      <SharedRecordSection v-if="isDraft || agreement.status === 'issued'" variant="panel" :title="t('vendor.agreements.figures.title')" data-testid="agreement-next">
        <div class="grid gap-4">
          <VendorAgreementFigures :terms="agreement.terms" :from="base?.terms ?? null" :subscription="deal.subscription" :amounts-only="amountsOnly" :issued="isDraft ? null : flow" />
          <p v-if="ownerReason" class="text-sm font-medium text-warning-800 dark:text-warning" data-testid="agreement-waiting">{{ ownerReason }}</p>
          <UAlert v-if="scheduledNotice" color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="scheduledNotice.title" :description="scheduledNotice.hint" data-testid="agreement-scheduled-notice" />
          <p v-if="isDraft && form.dirty.value" class="text-sm text-muted" data-testid="agreement-unsaved">{{ t('vendor.agreements.saveFirst') }}</p>
          <SharedInlineConfirm v-if="opened" :key="opened" :color="COLOR[opened]" :title="t(`${actionWords(opened)}.title`)" :description="t(`${actionWords(opened)}.hint`)" :confirm-label="t(`${actionWords(opened)}.action`)" :pending="busy === opened" :disabled="blocked" data-testid="agreement-confirm" @confirm="confirm(opened)" @cancel="opened = null">
            <SharedFormField v-if="WITH_REASON.includes(opened)" class="mt-3" name="agreement_reason" :label="t(opened === 'sendBack' ? 'vendor.agreements.actions.sendBack.reason' : 'vendor.common.reason')" required :error="reasonError" :submitted="reasonTried"><UTextarea v-model="reason" :maxlength="1000" class="w-full" :disabled="busy !== null" /></SharedFormField>
          </SharedInlineConfirm>
          <template v-else>
            <template v-if="approvable">
              <UButton block :color="ownerDecides ? 'primary' : 'neutral'" :variant="ownerDecides ? 'solid' : 'outline'" icon="i-lucide-badge-check" :disabled="!hydrated || busy !== null || form.dirty.value" data-testid="agreement-approve" @click="open('approve')">{{ t('vendor.agreements.actions.approve.action') }}</UButton>
              <UButton v-if="ownerDecides" block color="neutral" variant="outline" icon="i-lucide-undo-2" :disabled="!hydrated || busy !== null || form.dirty.value" data-testid="agreement-send-back" @click="open('sendBack')">{{ t('vendor.agreements.actions.sendBack.action') }}</UButton>
            </template>
            <UButton v-else-if="flow?.next === 'issue' && canWrite" block icon="i-lucide-send" :disabled="locked || form.dirty.value" data-testid="agreement-issue" @click="open('issue')">{{ t(`${actionWords('issue')}.action`) }}</UButton>
            <UButton v-else-if="reviewsTransfer" block icon="i-lucide-file-check" :to="reviewTo" data-testid="agreement-review-transfer">{{ t('vendor.agreements.actions.reviewTransfer') }}</UButton>
            <UButton v-else-if="flow?.next === 'repair_delivery'" block icon="i-lucide-wrench" :to="tabTo('workspace')" data-testid="agreement-repair">{{ t('vendor.agreements.actions.openWorkspace') }}</UButton>
            <UButton v-if="canRefund" block color="error" variant="outline" icon="i-lucide-undo-2" :disabled="!hydrated || busy !== null" data-testid="agreement-refund" @click="open('refund')">{{ t('vendor.agreements.actions.refund.action') }}</UButton>
            <UButton v-if="agreement.withdrawable && canWrite" block color="error" :variant="flow?.next === 'withdraw' ? 'solid' : 'outline'" icon="i-lucide-undo-2" :disabled="locked" data-testid="agreement-withdraw" @click="open('withdraw')">{{ t('vendor.agreements.actions.withdraw.action') }}</UButton>
            <UButton v-if="isDraft && canWrite" block color="error" variant="ghost" icon="i-lucide-trash-2" :disabled="locked" data-testid="agreement-discard" @click="open('discard')">{{ t('vendor.agreements.actions.discard.action') }}</UButton>
          </template>
        </div>
      </SharedRecordSection>
    </template>

    <template v-if="agreement && deal">
      <SharedUnsavedChanges :dirty="isDraft && form.dirty.value" guard-route-updates />
      <UAlert v-if="flow?.returned" color="warning" variant="subtle" icon="i-lucide-undo-2" :title="t('vendor.agreements.returned.title', { name: flow.returned.by.display_name, date: formatBusinessDate(flow.returned.at) })" data-testid="agreement-returned">
        <template #description><p dir="auto" class="whitespace-pre-line font-medium">{{ flow.returned.reason }}</p><p class="mt-1">{{ t('vendor.agreements.returned.hint') }}</p></template>
      </UAlert>
      <form v-if="isDraft && canWrite" class="grid gap-(--liwan-gap-section)" novalidate data-testid="deal-form" @submit.prevent="save">
        <SharedErrorSummary ref="summary" :title="t('vendor.agreements.errorSummary')" :errors="form.summary.value" />
        <VendorDealForm v-model="form.draft" :release="release" :guide-prices="deal.guidePrices" :terms="form.terms.value" :errors="form.errors.value" :submitted="form.attempted.value" :disabled="locked" :change="base" />
        <SharedFormActions>
          <UButton type="submit" :color="flow?.next === 'revise' ? 'primary' : 'neutral'" :variant="flow?.next === 'revise' ? 'solid' : 'outline'" icon="i-lucide-save" :loading="busy === 'save'" :disabled="locked || !form.dirty.value" data-testid="deal-save">{{ t('vendor.agreements.saveDraft') }}</UButton>
        </SharedFormActions>
      </form>
      <VendorAgreementTerms v-else :agreement="agreement" :release="releaseOfTerms" />
    </template>
  </SharedRecordPage>
</template>

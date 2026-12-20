<script setup lang="ts">
import type { Agreement } from '@liwan/commercial-contracts'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { useVendorAgreements } from '@/composables/useVendorAgreements'
import { useDealContext } from '@/composables/useDealContext'
import { useDealForm } from '@/composables/useDealForm'
import { agreementBadge, dealFigures, draftFromTerms, emptyDealDraft } from '@/utils/vendorAgreements'
import { formatBusinessDateTime } from '@/utils/vendorTime'
definePageMeta({ capability: 'vendor.subscriptions.manage' })
const { t } = useI18n(); const route = useRoute(); const { can } = useVendorContext(); const hydrated = useHydrated(); const api = useVendorAgreements()
const id = computed(() => String(route.params.id))
const agreementId = computed(() => String(route.params.agreementId))
const backTo = computed(() => safeReturnTo(route.query.returnTo, `/customers/${encodeURIComponent(id.value)}?tab=subscription`, ['/customers', '/overview']))
const { data: deal, error: dealError, pending, refresh, release, base } = await useDealContext(id, () => agreementId.value)
const agreement = computed<Agreement | undefined>(() => deal.value?.agreements.find(a => a.id === agreementId.value))
const error = computed(() => dealError.value ?? (deal.value && !agreement.value ? createError({ statusCode: 404, statusMessage: 'not_found' }) : null))
const isDraft = computed(() => agreement.value?.status === 'draft')
// A customer without a workspace gets one from the deal, which also needs the tenants grant; the control plane refuses it otherwise.
const canWrite = computed(() => can('vendor.subscriptions.manage') && (Boolean(deal.value?.customer.tenant_id) || can('vendor.tenants.manage')))
const stored = () => (agreement.value ? draftFromTerms(agreement.value.terms) : emptyDealDraft())
const form = useDealForm({ initial: stored(), release: () => release.value, base: () => base.value })
const releaseOfTerms = computed(() => deal.value?.releases.find(r => r.id === agreement.value?.terms.catalog_release_id))

type Action = 'save' | 'approve' | 'issue' | 'withdraw'
const busy = ref<Action | null>(null); const opened = ref<Exclude<Action, 'save'> | null>(null); const done = ref<string | null>(null); const merged = ref(false)
const reason = ref(''); const reasonTried = ref(false)
const reasonError = computed(() => (reason.value.trim().length < 3 ? t('vendor.common.reasonRequired') : undefined))
const summary = ref<{ focus: () => void } | null>(null)
const locked = computed(() => !hydrated.value || busy.value !== null || !canWrite.value)
const waiting = computed(() => Boolean(agreement.value?.needs_approval && !agreement.value.approval))
const waitingKey = computed(() => {
  const { floor_minor: floor, terms } = agreement.value!
  return floor === null ? 'waitingNoPrice' : terms.recurring_minor < floor ? 'waitingBelowFloor' : 'waitingAi'
})
const approvable = computed(() => isDraft.value && waiting.value && can('vendor.deals.approve'))
const figures = computed(() => (agreement.value ? dealFigures(agreement.value.terms, base.value?.terms ?? null, deal.value?.subscription ?? null, new Date()) : null))
// What issuing does, in the words of its button: a trial starts now, a change that waits is only scheduled, anything else becomes an invoice.
const issueKind = computed(() => (figures.value?.kind === 'trial' ? 'startTrial' : figures.value?.kind === 'renewal' ? 'schedule' : figures.value?.kind === 'trial_change' ? 'applyInTrial' : 'issueInvoice'))
// One key per draft as it stands: a retry after a lost answer replays the first one. An edit is another draft, so it takes another key.
const issueKey = ref<{ revision: number; key: string } | null>(null)

async function run(action: Action, work: (current: Agreement) => Promise<unknown>, message: string) {
  const current = agreement.value
  if (!hydrated.value || busy.value || !current || !(action === 'approve' ? approvable.value : canWrite.value)) return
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
  }, t(`vendor.agreements.actions.${issueKind.value}.done`))
}
function withReason(action: 'approve' | 'withdraw') {
  reasonTried.value = true
  if (reasonError.value) return
  const text = reason.value.trim()
  return action === 'approve'
    ? run('approve', a => api.approve(a.id, { edit_revision: a.edit_revision, digest: a.digest, reason: text }), t('vendor.agreements.actions.approve.done'))
    : run('withdraw', a => api.withdraw(a.id, { edit_revision: a.edit_revision, reason: text }), t('vendor.agreements.actions.withdraw.done'))
}
function open(action: Exclude<Action, 'save'>) { opened.value = action; reason.value = ''; reasonTried.value = false; form.refusal.value = null; done.value = null }
// Someone else saved first: their version becomes the stored one the form is compared with, and what was typed here stays in the fields.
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
  <SharedRecordPage :title="agreement ? t('vendor.agreements.number', { version: agreement.version }) : t('vendor.agreements.title')" :back-to="backTo" :loading="pending && !deal" :keep-content="Boolean(deal)" :error="error" @retry="refresh">
    <template v-if="agreement && deal" #summary>
      <div class="flex flex-wrap items-center gap-x-4 gap-y-2" data-testid="agreement-summary">
        <NuxtLink :to="`/customers/${encodeURIComponent(id)}`" dir="auto" class="font-medium hover:underline">{{ deal.customer.name }}</NuxtLink>
        <SharedStatusBadge :tone="agreementBadge(agreement).tone" :label="t(agreementBadge(agreement).labelKey)" data-testid="agreement-state" />
        <span v-if="agreement.approval" class="text-sm text-muted" data-testid="agreement-approval">{{ t('vendor.agreements.approvedBy', { name: agreement.approval.by.display_name, date: formatBusinessDateTime(agreement.approval.at) }) }}</span>
      </div>
    </template>

    <template v-if="agreement && deal" #aside>
      <SharedRecordSection v-if="isDraft || agreement.status === 'issued'" variant="panel" :title="t('vendor.agreements.figures.title')" data-testid="agreement-next">
        <div class="grid gap-4">
          <VendorAgreementFigures :terms="agreement.terms" :from="base?.terms ?? null" :subscription="deal.subscription" />
          <template v-if="isDraft">
            <p v-if="waiting" class="text-sm font-medium text-warning-800 dark:text-warning" data-testid="agreement-waiting">{{ t(`vendor.agreements.${waitingKey}`) }}</p>
            <p v-if="form.dirty.value" class="text-sm text-muted" data-testid="agreement-unsaved">{{ t('vendor.agreements.saveFirst') }}</p>
          </template>
          <template v-if="approvable">
            <SharedInlineConfirm v-if="opened === 'approve'" color="primary" :title="t('vendor.agreements.actions.approve.title')" :description="t('vendor.agreements.actions.approve.hint')" :confirm-label="t('vendor.agreements.actions.approve.action')" :pending="busy === 'approve'" :disabled="!hydrated || busy !== null || form.dirty.value" @confirm="withReason('approve')" @cancel="opened = null">
              <SharedFormField class="mt-3" name="approve_reason" :label="t('vendor.common.reason')" required :error="reasonError" :submitted="reasonTried"><UTextarea v-model="reason" :maxlength="1000" class="w-full" :disabled="busy !== null" /></SharedFormField>
            </SharedInlineConfirm>
            <UButton v-else block icon="i-lucide-badge-check" :disabled="!hydrated || busy !== null || form.dirty.value" data-testid="agreement-approve" @click="open('approve')">{{ t('vendor.agreements.actions.approve.action') }}</UButton>
          </template>
          <template v-else-if="isDraft && !waiting && canWrite">
            <SharedInlineConfirm v-if="opened === 'issue'" color="primary" :title="t(`vendor.agreements.actions.${issueKind}.title`)" :description="t(`vendor.agreements.actions.${issueKind}.hint`)" :confirm-label="t(`vendor.agreements.actions.${issueKind}.action`)" :pending="busy === 'issue'" :disabled="locked || form.dirty.value" @confirm="issue" @cancel="opened = null" />
            <UButton v-else block icon="i-lucide-send" :disabled="locked || form.dirty.value" data-testid="agreement-issue" @click="open('issue')">{{ t(`vendor.agreements.actions.${issueKind}.action`) }}</UButton>
          </template>
          <template v-else-if="agreement.status === 'issued' && canWrite">
            <SharedInlineConfirm v-if="opened === 'withdraw'" color="error" :title="t('vendor.agreements.actions.withdraw.title')" :description="t('vendor.agreements.actions.withdraw.hint')" :confirm-label="t('vendor.agreements.actions.withdraw.action')" :pending="busy === 'withdraw'" :disabled="locked" @confirm="withReason('withdraw')" @cancel="opened = null">
              <SharedFormField class="mt-3" name="withdraw_reason" :label="t('vendor.common.reason')" required :error="reasonError" :submitted="reasonTried"><UTextarea v-model="reason" :maxlength="1000" class="w-full" :disabled="busy !== null" /></SharedFormField>
            </SharedInlineConfirm>
            <UButton v-else block color="error" variant="outline" icon="i-lucide-undo-2" :disabled="locked" data-testid="agreement-withdraw" @click="open('withdraw')">{{ t('vendor.agreements.actions.withdraw.action') }}</UButton>
          </template>
        </div>
      </SharedRecordSection>
    </template>

    <template v-if="agreement && deal">
      <div role="status" aria-live="polite"><UAlert v-if="done" color="success" variant="subtle" icon="i-lucide-check" :title="done" data-testid="agreement-done" /></div>
      <UAlert v-if="form.alert.value" color="error" variant="subtle" role="alert" :title="form.alert.value" data-testid="agreement-failure">
        <template v-if="form.refusal.value?.conflict" #actions><UButton color="neutral" variant="outline" size="sm" icon="i-lucide-refresh-cw" :disabled="!hydrated || busy !== null" data-testid="agreement-load-newer" @click="loadNewer">{{ t('vendor.agreements.loadNewer') }}</UButton></template>
      </UAlert>
      <UAlert v-if="merged" color="warning" variant="subtle" icon="i-lucide-git-compare" :title="t('vendor.agreements.newerLoaded')" :description="t('vendor.agreements.newerLoadedHint')" data-testid="agreement-merged">
        <template #actions><UButton color="neutral" variant="outline" size="sm" @click="useStored">{{ t('vendor.agreements.useStored') }}</UButton></template>
      </UAlert>
      <SharedUnsavedChanges :dirty="isDraft && form.dirty.value" guard-route-updates />
      <form v-if="isDraft && canWrite" class="grid gap-(--liwan-gap-section)" novalidate data-testid="deal-form" @submit.prevent="save">
        <SharedErrorSummary ref="summary" :title="t('vendor.agreements.errorSummary')" :errors="form.summary.value" />
        <VendorDealForm v-model="form.draft" :release="release" :guide-prices="deal.guidePrices" :terms="form.terms.value" :errors="form.errors.value" :submitted="form.attempted.value" :disabled="locked" :change="base" />
        <SharedFormActions>
          <UButton type="submit" color="neutral" variant="outline" icon="i-lucide-save" :loading="busy === 'save'" :disabled="locked || !form.dirty.value" data-testid="deal-save">{{ t('vendor.agreements.saveDraft') }}</UButton>
        </SharedFormActions>
      </form>
      <VendorAgreementTerms v-else :agreement="agreement" :release="releaseOfTerms" />
    </template>
  </SharedRecordPage>
</template>

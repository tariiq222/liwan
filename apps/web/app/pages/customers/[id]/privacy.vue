<script setup lang="ts">
import type { CustomerErase, CustomerEraseResult } from '@liwan/contracts'
import { formatDate } from '@liwan/ui/app/utils/formatDate'
import { recordParentTo } from '@/utils/recordListOrigin'
import { ApiError } from '@/composables/useApi'
import CustomerEraseConfirm from '@/components/customers/CustomerEraseConfirm.vue'
import CustomerErasePreview from '@/components/customers/CustomerErasePreview.vue'
import CustomerPrivacyExport from '@/components/customers/CustomerPrivacyExport.vue'
import { customerPrivacyRefusal, type CustomerPrivacyRefusal } from '@/composables/customers/customerPrivacyErrors'
import { canRunErase, privacyKeyLabels } from '@/composables/customers/customerPrivacyView'
import { useCustomer } from '@/composables/customers/useCustomers'
import { useCustomerErasePreview, useEraseCustomer, useExportCustomerPrivacy } from '@/composables/customers/useCustomerPrivacy'

// Privacy requests about one customer (PDPL): the export and the erase, on a page of their own under the record
// (DESIGN.md section 5: records and edits are pages, a destructive step is confirmed inline). Both are system
// administrator rights; without them the page is forbidden and sends no request.
const route = useRoute()
const sourcePaths = useRecordListPaths(['/customers'])
const { t, te } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canErase = computed(() => can('customers.erase'))
const canExport = computed(() => can('customers.privacy.export'))
const allowed = computed(() => canErase.value || canExport.value)
const query = useCustomer(computed(() => allowed.value && validId.value ? id.value : null))
const customer = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (validId.value ? null : new ApiError(404, 'not_found', t('errors.generic'))))
const backTo = computed(() => validId.value
  ? recordParentTo(`/customers/${id.value}`, {
      ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
    }, sourcePaths.value, route.hash)
  : '/customers')

// Export
const exporter = useExportCustomerPrivacy()
const exportRefusal = ref<CustomerPrivacyRefusal | null>(null)
async function exportData(reason: string) {
  exportRefusal.value = null
  try { await exporter.mutateAsync({ id: id.value, body: { reason } }) }
  catch (failure) { exportRefusal.value = customerPrivacyRefusal(failure) }
}

// Erase: the review comes first and its token is spent by the erase.
const previewer = useCustomerErasePreview()
const eraser = useEraseCustomer()
const preview = computed(() => previewer.data.value)
const reviewFailed = ref(false)
const notice = ref<'token' | 'conflict' | null>(null)
const eraseRefusal = ref<CustomerPrivacyRefusal | null>(null)
// The answer of the erase run on this visit: the request's dates and what stayed.
const result = ref<CustomerEraseResult | null>(null)
const erased = computed(() => result.value !== null || customer.value?.erased === true || preview.value?.customer.erased === true)
const receipt = useTemplateRef<HTMLElement>('receipt')
const mayConfirm = computed(() => !!preview.value && !erased.value && canRunErase(preview.value))

async function review(reason: 'token' | 'conflict' | null = null) {
  reviewFailed.value = false
  eraseRefusal.value = null
  notice.value = reason
  try { await previewer.mutateAsync(id.value) }
  catch { reviewFailed.value = true; notice.value = null }
}
function closeReview() {
  previewer.reset()
  eraseRefusal.value = null
  notice.value = null
}
async function erase(value: Omit<CustomerErase, 'token'>) {
  if (!preview.value) return
  eraseRefusal.value = null
  notice.value = null
  try {
    result.value = await eraser.mutateAsync({ id: id.value, body: { token: preview.value.token, ...value } })
  } catch (failure) {
    const refusal = customerPrivacyRefusal(failure)
    // A spent or expired token and a changed customer both need a fresh review before anything else.
    if (refusal.kind === 'token' || refusal.kind === 'conflict') await review(refusal.kind)
    else eraseRefusal.value = refusal
    return
  }
  // The confirm step leaves the page with the button that held the focus: the receipt takes it.
  await nextTick()
  receipt.value?.focus()
}
// One line per key the erase left in place, with why it stayed. The fixed key is a sentence of its own.
const labels = privacyKeyLabels(t, te)
const kept = computed(() => (result.value?.retained ?? []).map(key => key === 'records_kept_by_law'
  ? { key, title: labels.notCovered(key), why: null }
  : { key, title: labels.item(key), why: labels.keptWhy(key) }))
// The server's own list of what blocks the erase replaces the one the review showed.
const shownPreview = computed(() => {
  const current = preview.value
  if (!current) return undefined
  return eraseRefusal.value?.kind === 'incomplete' ? { ...current, incomplete: eraseRefusal.value.incomplete } : current
})
const eraseMessage = computed(() => {
  const kind = eraseRefusal.value?.kind
  return kind === 'forbidden' || kind === 'missing' ? t(`customers.privacy.erase.refused.${kind}`)
    : kind === 'other' ? t('customers.privacy.erase.refused.other') : null
})
const confirmable = computed(() => mayConfirm.value && eraseRefusal.value?.kind !== 'incomplete')
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('customers.privacy.title')" :back-to="backTo" />
    <SharedForbiddenState v-if="!allowed" :description="t('customers.privacy.forbidden')" />
    <SharedPageState empty-icon="i-lucide-contact-round" v-else :loading="validId && query.isLoading.value" :error="pageError" :empty="!customer" @retry="query.refetch">
      <div v-if="customer" class="space-y-(--liwan-gap-section)">
        <p class="text-muted">{{ t('customers.privacy.intro') }}</p>

        <CustomerPrivacyExport
          v-if="canExport"
          :pending="exporter.isPending.value"
          :failed="!!exportRefusal && exportRefusal.kind !== 'reason'"
          :reason-refused="exportRefusal?.kind === 'reason'"
          @submit="exportData"
        />

        <SharedFormSection v-if="canErase" :title="t('customers.privacy.erase.title')" :description="t('customers.privacy.erase.description')" panel>
          <div class="space-y-4" data-testid="customer-erase-section">
            <div v-if="result" ref="receipt" tabindex="-1" role="group" :aria-label="t('customers.privacy.erase.done.title')" class="space-y-4 rounded-control outline-none focus-visible:ring-2 focus-visible:ring-primary" data-testid="customer-erase-receipt">
              <UAlert color="success" variant="subtle" icon="i-lucide-circle-check" role="status" :title="t('customers.privacy.erase.done.title')" :description="t('customers.privacy.erase.done.description')" data-testid="customer-erase-done" />
              <dl v-if="result.received_on && result.reply_due" class="grid gap-3 sm:grid-cols-2" data-testid="customer-erase-dates">
                <div>
                  <dt class="text-sm text-muted">{{ t('customers.privacy.erase.done.receivedOn') }}</dt>
                  <dd class="font-medium" data-testid="customer-erase-received-on">{{ formatDate(result.received_on) }}</dd>
                </div>
                <div>
                  <dt class="text-sm text-muted">{{ t('customers.privacy.erase.done.replyDue') }}</dt>
                  <dd class="font-medium" data-testid="customer-erase-reply-due">{{ formatDate(result.reply_due) }}</dd>
                </div>
              </dl>
              <section v-if="kept.length" :aria-label="t('customers.privacy.erase.done.kept')">
                <h3 class="font-medium">{{ t('customers.privacy.erase.done.kept') }}</h3>
                <ul class="mt-2 divide-y divide-default rounded-control border border-default">
                  <li v-for="entry in kept" :key="entry.key" class="px-3 py-2" :data-testid="`customer-erase-kept-${entry.key}`">
                    <p>{{ entry.title }}</p>
                    <p v-if="entry.why" class="text-sm text-muted">{{ entry.why }}</p>
                  </li>
                </ul>
              </section>
            </div>
            <UAlert v-else-if="erased" color="neutral" variant="subtle" icon="i-lucide-shield-check" role="status" :title="t('customers.privacy.erase.erased.title')" :description="t('customers.privacy.erase.erased.description')" data-testid="customer-erase-already" />
            <template v-else>
              <UAlert v-if="notice" color="warning" variant="subtle" icon="i-lucide-refresh-cw" role="status" :title="t(`customers.privacy.erase.refused.${notice}`)" data-testid="customer-erase-notice" />
              <UAlert v-if="reviewFailed" color="error" variant="subtle" icon="i-lucide-circle-alert" role="alert" :title="t('customers.privacy.erase.reviewFailed')" />
              <UAlert v-if="eraseMessage" color="error" variant="subtle" icon="i-lucide-circle-alert" role="alert" :title="eraseMessage" data-testid="customer-erase-error" />
              <CustomerErasePreview v-if="shownPreview" :preview="shownPreview" />
              <CustomerEraseConfirm
                v-if="confirmable"
                :customer-name="customer.name"
                :pending="eraser.isPending.value"
                :name-refused="eraseRefusal?.kind === 'confirmation'"
                :reason-refused="eraseRefusal?.kind === 'reason'"
                :received-refused="eraseRefusal?.kind === 'received'"
                @confirm="erase"
                @cancel="closeReview"
              />
              <SharedFormActions v-if="!confirmable">
                <UButton :icon="preview ? 'i-lucide-refresh-cw' : 'i-lucide-list-checks'" :color="preview ? 'neutral' : 'primary'" :variant="preview ? 'outline' : 'solid'" :disabled="!hydrated" :loading="previewer.isPending.value" :label="previewer.isPending.value ? t('customers.privacy.erase.reviewing') : t(preview ? 'customers.privacy.erase.reviewAgain' : 'customers.privacy.erase.review')" data-testid="customer-erase-review" @click="review()" />
              </SharedFormActions>
            </template>
          </div>
        </SharedFormSection>
      </div>
    </SharedPageState>
  </SharedPageContainer>
</template>

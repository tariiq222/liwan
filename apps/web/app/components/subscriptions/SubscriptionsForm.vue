<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import { SubscriptionCycleSchema, type CustomerPick, type Subscription, type SubscriptionCycle } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { saveErrorMessage } from '@/utils/formFeedback'
import { companyDay } from '@/composables/subscriptions/subscriptionsActions'
import {
  SUBSCRIPTION_ADMIN_NAME_MAX,
  emptySubscriptionDraft,
  hasSubscriptionDraftErrors,
  subscriptionCreateBody,
  subscriptionDraftSnapshot,
  validateSubscriptionDraft,
  type SubscriptionDraft,
  type SubscriptionDraftErrors,
} from '@/composables/subscriptions/subscriptionsDraft'
import { subscriptionFormField, subscriptionRefusalKey } from '@/composables/subscriptions/subscriptionsErrors'
import { useCreateSubscription } from '@/composables/subscriptions/useSubscriptions'
import { useSubscriptionsSettings } from '@/composables/subscriptions/useSubscriptionsSettings'
import SubscriptionsLinesEditor from './SubscriptionsLinesEditor.vue'

// The create form of the route-backed panel: the customer, the salesperson (the caller unless another is chosen), the
// billing cycle and the first billing day (the tenant's defaults when left alone), the customer's administrator and the
// lines. The server prices a line left without a price from its product. A refusal on a field is shown at that field,
// any other at the top.
const props = defineProps<{ backTo: RouteLocationRaw }>()
const emit = defineEmits<{ saved: [subscription: Subscription] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const settings = useSubscriptionsSettings(computed(() => can('subscriptions.read')))
const defaultCycle = computed<SubscriptionCycle>(() => settings.data.value?.default_cycle ?? 'monthly')
const defaultFoundingDays = computed(() => settings.data.value?.default_founding_days)

const draft = ref<SubscriptionDraft>(emptySubscriptionDraft())
const savedState = ref(subscriptionDraftSnapshot(draft.value))
const dirty = computed(() => savedState.value !== subscriptionDraftSnapshot(draft.value))
const cycle = computed(() => draft.value.cycle ?? defaultCycle.value)
function chooseCycle(value: string) {
  const parsed = SubscriptionCycleSchema.safeParse(value)
  if (parsed.success) draft.value.cycle = parsed.data
}
const cycleItems = computed(() => SubscriptionCycleSchema.options.map(value => ({ value, label: t(`subscriptions.cycle.${value}`) })))

const checked = ref<SubscriptionDraftErrors | null>(null)
const errors = computed<SubscriptionDraftErrors>(() => checked.value ? validateSubscriptionDraft(draft.value) : { customer: false, noLines: false, adminName: false, adminLogin: false, workspaceSlug: false, lines: [] })
const formError = ref<unknown>(null)
const formHost = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
watch(draft, () => { formError.value = null }, { deep: true })
const refusedField = computed(() => subscriptionFormField(formError.value))
const refusalMessage = computed(() => {
  if (!formError.value) return ''
  const key = subscriptionRefusalKey(formError.value)
  return key ? t(key) : saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain'))
})
// A live subscription the customer already has is a refusal about the customer, though it is not a 422 on a field.
const liveRefusal = computed(() => (formError.value as { details?: { reason?: string } } | null)?.details?.reason === 'customer_has_live_subscription')
const fieldError = (field: NonNullable<ReturnType<typeof subscriptionFormField>>) => refusedField.value === field ? refusalMessage.value : undefined
const alertVisible = computed(() => !!formError.value && !refusedField.value && !liveRefusal.value)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!checked.value) return []
  const list: ErrorSummaryItem[] = []
  if (errors.value.customer) list.push({ field: 'subscriptions-customer', message: t('subscriptions.form.customerRequired') })
  if (errors.value.adminName) list.push({ field: 'subscriptions-admin-name', message: t('subscriptions.form.adminNameRequired') })
  if (errors.value.adminLogin) list.push({ field: 'subscriptions-admin-login', message: t('subscriptions.form.adminLoginRequired') })
  if (errors.value.workspaceSlug) list.push({ field: 'subscriptions-workspace-slug', message: t('subscriptions.form.workspaceSlugInvalid') })
  if (errors.value.noLines) list.push({ field: 'subscriptions-lines', message: t('subscriptions.lines.errors.none') })
  errors.value.lines.forEach((problems, index) => {
    if (problems.product || problems.duplicate) list.push({ field: `subscriptions-line-product-${index}`, message: t(problems.duplicate ? 'subscriptions.lines.errors.duplicate' : 'subscriptions.lines.errors.product') })
    if (problems.quantity) list.push({ field: `subscriptions-line-quantity-${index}`, message: t('subscriptions.lines.errors.quantity') })
    if (problems.price) list.push({ field: `subscriptions-line-price-${index}`, message: t('subscriptions.lines.errors.price') })
  })
  return list
})

const { mutateAsync: create, isPending: pending } = useCreateSubscription()
const off = computed(() => !hydrated.value || pending.value)
function customerChosen(customer: CustomerPick | null) { draft.value.customerName = customer?.name ?? '' }

let submitting = false
async function submit() {
  if (off.value || submitting) return
  checked.value = validateSubscriptionDraft(draft.value)
  if (hasSubscriptionDraftErrors(checked.value)) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formHost.value && first && focusFormField(formHost.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  submitting = true
  formError.value = null
  try {
    const saved = await create({ body: subscriptionCreateBody(draft.value) })
    savedState.value = subscriptionDraftSnapshot(draft.value)
    emit('saved', saved)
  } catch (error) {
    formError.value = error
  } finally { submitting = false }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <div ref="formHost">
    <UForm :state="draft" class="liwan-form" method="post" :loading-auto="false" novalidate @submit="submit">
      <SharedErrorSummary ref="summaryRef" :title="t('subscriptions.form.errorSummary')" :errors="summaryErrors" />
      <UAlert v-if="alertVisible" role="alert" color="error" variant="subtle" :title="t('subscriptions.form.saveError')" :description="refusalMessage" data-testid="subscriptions-form-error" />
      <SharedFormSection panel :title="t('subscriptions.form.header')" :description="t('subscriptions.form.headerHint')">
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField class="liwan-span-full" data-field="subscriptions-customer" :label="t('subscriptions.form.customer')" name="subscriptions-customer" required :error="errors.customer ? t('subscriptions.form.customerRequired') : fieldError('customer_id') ?? (liveRefusal ? refusalMessage : undefined)">
            <SharedCustomerPicker v-model="draft.customerId" :selected="draft.customerId ? { id: draft.customerId, name: draft.customerName } : null" :disabled="off" :aria-label="t('subscriptions.form.customer')" @resolve="customerChosen" />
          </UFormField>
          <UFormField :label="t('subscriptions.form.seller')" name="subscriptions-seller" :help="t('subscriptions.form.sellerHint')" :error="fieldError('user_id')">
            <SharedPersonPicker v-model="draft.sellerId" value-key="user_id" :placeholder="t('subscriptions.form.sellerPlaceholder')" :disabled="off" data-testid="subscriptions-seller" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection panel :title="t('subscriptions.form.plan')" :description="t('subscriptions.form.planHint')">
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField class="liwan-span-full" :label="t('subscriptions.form.cycle')" name="subscriptions-cycle" :help="t('subscriptions.form.cycleHint')" :error="fieldError('cycle')">
            <SharedSegmentedControl :model-value="cycle" :label="t('subscriptions.form.cycle')" :items="cycleItems" :disabled="off" data-testid="subscriptions-cycle" @update:model-value="chooseCycle" />
          </UFormField>
          <UFormField :label="t('subscriptions.form.foundingEnds')" name="subscriptions-founding-ends" :help="defaultFoundingDays === undefined ? undefined : t('subscriptions.form.foundingEndsHint', { days: defaultFoundingDays }, defaultFoundingDays)" :error="fieldError('founding_ends_on')">
            <SharedDateField v-model="draft.foundingEndsOn" :min-value="companyDay()" :disabled="off" data-testid="subscriptions-founding-ends" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection panel :title="t('subscriptions.form.admin')" :description="t('subscriptions.form.adminHint')">
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField data-field="subscriptions-admin-name" :label="t('subscriptions.form.adminName')" name="subscriptions-admin-name" required :error="errors.adminName ? t('subscriptions.form.adminNameRequired') : fieldError('admin_name')">
            <UInput v-model="draft.adminName" class="w-full" :maxlength="SUBSCRIPTION_ADMIN_NAME_MAX" :disabled="off" data-testid="subscriptions-admin-name" />
          </UFormField>
          <UFormField data-field="subscriptions-admin-login" :label="t('subscriptions.form.adminLogin')" name="subscriptions-admin-login" required :help="t('subscriptions.form.adminLoginHint')" :error="errors.adminLogin ? t('subscriptions.form.adminLoginRequired') : fieldError('admin_login')">
            <UInput v-model="draft.adminLogin" type="email" dir="ltr" class="w-full" :maxlength="100" :disabled="off" data-testid="subscriptions-admin-login" />
          </UFormField>
          <UFormField class="liwan-span-full" data-field="subscriptions-workspace-slug" :label="t('subscriptions.form.workspaceSlug')" name="subscriptions-workspace-slug" :help="t('subscriptions.form.workspaceSlugHint')" :error="errors.workspaceSlug ? t('subscriptions.form.workspaceSlugInvalid') : fieldError('workspace_slug')">
            <UInput v-model="draft.workspaceSlug" dir="ltr" class="w-full" :maxlength="30" autocapitalize="off" spellcheck="false" :disabled="off" data-testid="subscriptions-workspace-slug" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection panel data-field="subscriptions-lines" :title="t('subscriptions.form.lines')" :description="t('subscriptions.form.linesHint')">
        <UAlert v-if="errors.noLines" role="alert" color="error" variant="subtle" :title="t('subscriptions.lines.errors.none')" />
        <UAlert v-if="refusedField === 'lines'" role="alert" color="error" variant="subtle" :title="refusalMessage" data-testid="subscriptions-lines-refused" />
        <SubscriptionsLinesEditor v-model="draft.lines" :errors="errors.lines" :disabled="off" />
      </SharedFormSection>
      <SharedFormActions>
        <UButton type="button" color="neutral" variant="outline" :to="props.backTo" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" icon="i-lucide-plus" :disabled="off" :loading="pending" :label="t('subscriptions.form.create')" data-testid="subscriptions-submit" />
      </SharedFormActions>
    </UForm>
  </div>
</template>

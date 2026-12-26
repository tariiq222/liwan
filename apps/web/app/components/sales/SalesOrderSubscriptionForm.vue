<script setup lang="ts">
import {
  SALES_SUBSCRIPTION_LIMITS,
  SubscriptionCycleSchema,
  type SalesOrderSubscription,
  type SalesSubscriptionTerms,
} from '@liwan/contracts'
import { focusFormField } from '@liwan/ui/app/utils/formErrors'
import { companyDay } from '@/utils/companyDay'
import {
  salesRefusalKey,
  salesSubscriptionErrorKey,
  salesSubscriptionField,
  salesSubscriptionProblemReason,
} from '@/composables/sales/salesErrors'
import {
  hasSalesSubscriptionDraftErrors,
  salesSubscriptionDraftFromTerms,
  salesSubscriptionDraftSnapshot,
  salesSubscriptionPutBody,
  validateSalesSubscriptionDraft,
  type SalesSubscriptionDraft,
  type SalesSubscriptionDraftErrors,
} from '@/composables/sales/salesSubscriptionDraft'
import { useClearSalesSubscriptionTerms, useSetSalesSubscriptionTerms } from '@/composables/sales/useSalesSubscriptionTerms'

const NO_ERRORS: SalesSubscriptionDraftErrors = { cycle: false, foundingEndsOn: false, adminName: false, adminLogin: false, workspaceSlug: false }

// Inline panel on /sales/{id} to attach, update or remove subscription terms on an editable draft quotation.
const props = defineProps<{ orderId: number; terms: SalesSubscriptionTerms | null }>()
const emit = defineEmits<{ done: [saved: SalesOrderSubscription]; cancel: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: saveTerms, isPending: saving } = useSetSalesSubscriptionTerms()
const { mutateAsync: clearTerms, isPending: removing } = useClearSalesSubscriptionTerms()

const today = computed(() => companyDay())
const draft = ref<SalesSubscriptionDraft>(salesSubscriptionDraftFromTerms(props.terms))
const savedState = ref(salesSubscriptionDraftSnapshot(draft.value))
const dirty = computed(() => savedState.value !== salesSubscriptionDraftSnapshot(draft.value))
const checked = ref(false)
const failure = ref<unknown>(null)
const confirmingRemove = ref(false)
const formHost = ref<HTMLElement | null>(null)

watch(() => props.orderId, () => {
  draft.value = salesSubscriptionDraftFromTerms(props.terms)
  savedState.value = salesSubscriptionDraftSnapshot(draft.value)
  checked.value = false
  failure.value = null
  confirmingRemove.value = false
})
watch(() => props.terms, (next) => {
  if (!dirty.value) {
    draft.value = salesSubscriptionDraftFromTerms(next)
    savedState.value = salesSubscriptionDraftSnapshot(draft.value)
  }
})
watch(draft, () => { failure.value = null }, { deep: true })

const cycleItems = computed(() => SubscriptionCycleSchema.options.map(value => ({ value, label: t(`sales.subscription.cycle.${value}`) })))
function chooseCycle(value: string) {
  const parsed = SubscriptionCycleSchema.safeParse(value)
  if (parsed.success) draft.value.cycle = parsed.data
}

const errors = computed<SalesSubscriptionDraftErrors>(() => checked.value ? validateSalesSubscriptionDraft(draft.value, today.value) : NO_ERRORS)
const refusedField = computed(() => salesSubscriptionField(failure.value))
const refusedReason = computed(() => salesSubscriptionProblemReason(failure.value))
const adminMissing = computed(() => refusedReason.value === 'administrator_missing')
const refusalMessage = computed(() => {
  if (!failure.value) return ''
  const key = salesSubscriptionErrorKey(failure.value) ?? salesRefusalKey(failure.value)
  if (key) return t(key)
  const status = (failure.value as { status?: unknown } | null)?.status
  return status === 0 ? t('errors.saveUncertain') : t('errors.generic')
})
const alertVisible = computed(() => Boolean(failure.value && !refusedField.value))

const cycleError = computed(() => errors.value.cycle ? t('sales.subscription.errors.cycle') : refusedField.value === 'cycle' ? refusalMessage.value : undefined)
const foundingEndsError = computed(() => errors.value.foundingEndsOn ? t('sales.subscription.errors.founding_ends_on') : refusedField.value === 'founding_ends_on' ? refusalMessage.value : undefined)
const adminNameError = computed(() => errors.value.adminName ? t('sales.subscription.errors.admin_name') : refusedField.value === 'admin_name' || adminMissing.value ? refusalMessage.value : undefined)
const adminLoginError = computed(() => errors.value.adminLogin ? t('sales.subscription.errors.admin_login') : refusedField.value === 'admin_login' || adminMissing.value ? refusalMessage.value : undefined)
const workspaceSlugError = computed(() => errors.value.workspaceSlug ? t('sales.subscription.errors.workspace_slug') : refusedField.value === 'workspace_slug' ? refusalMessage.value : undefined)

const busy = computed(() => saving.value || removing.value)
const off = computed(() => !hydrated.value || busy.value)

function firstInvalidField(current: SalesSubscriptionDraftErrors): string | null {
  if (current.cycle) return 'sales-subscription-cycle'
  if (current.foundingEndsOn) return 'sales-subscription-founding-ends'
  if (current.adminName) return 'sales-subscription-admin-name'
  if (current.adminLogin) return 'sales-subscription-admin-login'
  if (current.workspaceSlug) return 'sales-subscription-workspace-slug'
  return null
}

async function save() {
  if (off.value) return
  checked.value = true
  failure.value = null
  const current = validateSalesSubscriptionDraft(draft.value, today.value)
  if (hasSalesSubscriptionDraftErrors(current)) {
    await nextTick()
    const field = firstInvalidField(current)
    if (formHost.value && field) focusFormField(formHost.value, field)
    return
  }
  try {
    const saved = await saveTerms({ id: props.orderId, terms: salesSubscriptionPutBody(draft.value) })
    savedState.value = salesSubscriptionDraftSnapshot(draft.value)
    emit('done', saved)
  } catch (error) {
    failure.value = error
  }
}

async function remove() {
  if (off.value) return
  failure.value = null
  try {
    const saved = await clearTerms(props.orderId)
    confirmingRemove.value = false
    savedState.value = salesSubscriptionDraftSnapshot(draft.value)
    emit('done', saved)
  } catch (error) {
    confirmingRemove.value = false
    failure.value = error
  }
}
</script>

<template>
  <SharedUnsavedChanges :dirty="dirty" />
  <SharedSubCard data-testid="sales-subscription-form">
    <div ref="formHost">
      <form class="grid gap-4" novalidate @submit.prevent="save">
        <div>
          <p class="font-medium text-highlighted">{{ t('sales.subscription.form.title') }}</p>
          <p class="text-sm text-muted">{{ t('sales.subscription.form.hint') }}</p>
        </div>
        <UAlert
          v-if="alertVisible"
          role="alert"
          color="error"
          variant="subtle"
          :title="t('sales.subscription.form.saveError')"
          :description="refusalMessage"
          data-testid="sales-subscription-form-error"
        />
        <div class="liwan-auto-grid liwan-field-grid">
          <UFormField class="liwan-span-full" data-field="sales-subscription-cycle" :label="t('sales.subscription.form.cycle')" :help="t('sales.subscription.form.cycleHint')" :error="cycleError" required>
            <SharedSegmentedControl :model-value="draft.cycle" :label="t('sales.subscription.form.cycle')" :items="cycleItems" :disabled="off" data-testid="sales-subscription-cycle-input" @update:model-value="chooseCycle" />
          </UFormField>
          <UFormField data-field="sales-subscription-founding-ends" :label="t('sales.subscription.form.foundingEnds')" :help="t('sales.subscription.form.foundingEndsHint')" :error="foundingEndsError" required>
            <SharedDateField v-model="draft.foundingEndsOn" :min-value="today" :disabled="off" data-testid="sales-subscription-founding-ends-input" />
          </UFormField>
          <UFormField data-field="sales-subscription-admin-name" :label="t('sales.subscription.form.adminName')" :error="adminNameError" required>
            <UInput v-model="draft.adminName" class="w-full" :maxlength="SALES_SUBSCRIPTION_LIMITS.adminName" :disabled="off" data-testid="sales-subscription-admin-name-input" />
          </UFormField>
          <UFormField data-field="sales-subscription-admin-login" :label="t('sales.subscription.form.adminLogin')" :help="t('sales.subscription.form.adminLoginHint')" :error="adminLoginError" required>
            <UInput v-model="draft.adminLogin" type="email" dir="ltr" class="w-full" :disabled="off" data-testid="sales-subscription-admin-login-input" />
          </UFormField>
          <UFormField class="liwan-span-full" data-field="sales-subscription-workspace-slug" :label="t('sales.subscription.form.workspaceSlug')" :help="t('sales.subscription.form.workspaceSlugHint')" :error="workspaceSlugError">
            <UInput v-model="draft.workspaceSlug" dir="ltr" class="w-full" autocapitalize="off" spellcheck="false" :disabled="off" data-testid="sales-subscription-workspace-slug-input" />
          </UFormField>
        </div>
        <SharedInlineConfirm
          v-if="props.terms && confirmingRemove"
          color="error"
          :title="t('sales.subscription.form.removeConfirmTitle')"
          :description="t('sales.subscription.form.removeConfirmHint')"
          :confirm-label="t('sales.subscription.form.removeConfirmAction')"
          :cancel-label="t('app.cancel')"
          :pending="removing"
          @confirm="remove"
          @cancel="confirmingRemove = false"
        />
        <div class="flex flex-wrap items-center gap-2">
          <UButton type="submit" color="primary" :label="t('sales.subscription.form.save')" :loading="saving" :disabled="off" data-testid="sales-subscription-save" />
          <UButton type="button" color="neutral" variant="outline" :label="t('app.cancel')" :disabled="busy" data-testid="sales-subscription-cancel" @click="emit('cancel')" />
          <UButton
            v-if="props.terms"
            type="button"
            color="error"
            variant="outline"
            icon="i-lucide-trash-2"
            class="ms-auto"
            :label="t('sales.subscription.form.remove')"
            :disabled="off"
            data-testid="sales-subscription-remove"
            @click="confirmingRemove = !confirmingRemove"
          />
        </div>
      </form>
    </div>
  </SharedSubCard>
</template>

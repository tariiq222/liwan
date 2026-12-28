<script setup lang="ts">
import { AdminLoginSchema, WorkspaceSlugSchema, type SubscriptionEdit } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { ApiError } from '@/composables/useApi'
import { saveErrorMessage } from '@/utils/formFeedback'
import { SUBSCRIPTION_REASON_MAX } from '@/composables/subscriptions/subscriptionsDraft'
import { subscriptionFormField, subscriptionRefusalKey } from '@/composables/subscriptions/subscriptionsErrors'
import { useSubscription, useEditSubscription } from '@/composables/subscriptions/useSubscriptions'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canManage = computed(() => can('subscriptions.manage'))
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : null
})
// Returning to the record keeps its own owning-list URL, including its filters.
const backTo = computed(() => safeReturnTo(route.query.returnTo, `/subscriptions/${id.value ?? ''}`, [`/subscriptions/${id.value ?? ''}`]))
const query = useSubscription(id)
const subscription = computed(() => query.data.value)
const pageError = computed(() => query.error.value ?? (id.value ? null : new ApiError(404, 'not_found', t('subscriptions.errors.notFound'))))
const editable = computed(() => !!subscription.value && canManage.value && subscription.value.status !== 'ended' && subscription.value.delivery_state !== 'delivered')

const adminLogin = ref('')
const workspaceSlug = ref('')
const reason = ref('')
const baseline = ref<{ id: number; revision: number; login: string; slug: string } | null>(null)
const saved = ref(false)
const normalizedLogin = computed(() => adminLogin.value.trim())
const normalizedSlug = computed(() => workspaceSlug.value.trim().toLowerCase())
const changed = computed(() => !!baseline.value && (normalizedLogin.value !== baseline.value.login || normalizedSlug.value !== baseline.value.slug))
const dirty = computed(() => !saved.value && (changed.value || !!reason.value.trim()))
const formError = ref<unknown>(null)
const stale = ref(false)
const submitted = ref(false)
function loadDraft() {
  const record = subscription.value
  if (!record || record.id !== id.value) return
  baseline.value = { id: record.id, revision: record.revision, login: record.admin.login, slug: record.workspace_slug ?? '' }
  adminLogin.value = record.admin.login
  workspaceSlug.value = record.workspace_slug ?? ''
  reason.value = ''
  formError.value = null
  stale.value = false
  submitted.value = false
  saved.value = false
}
watch(subscription, (record) => {
  if (!record || record.id !== id.value) return
  if (baseline.value?.id === record.id && dirty.value) return
  loadDraft()
}, { immediate: true })

const emailError = computed(() => !normalizedLogin.value || (normalizedLogin.value !== baseline.value?.login && !AdminLoginSchema.safeParse(normalizedLogin.value).success))
const slugError = computed(() => !!normalizedSlug.value && !WorkspaceSlugSchema.safeParse(normalizedSlug.value).success)
const reasonError = computed(() => !reason.value.trim() || reason.value.trim().length > SUBSCRIPTION_REASON_MAX)
const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!submitted.value) return []
  const errors: ErrorSummaryItem[] = []
  if (emailError.value) errors.push({ field: 'subscriptions-edit-login', message: t('subscriptions.form.adminLoginRequired') })
  if (slugError.value) errors.push({ field: 'subscriptions-edit-slug', message: t('subscriptions.form.workspaceSlugInvalid') })
  if (reasonError.value) errors.push({ field: 'subscriptions-edit-reason', message: t('subscriptions.foundingEdit.reasonRequired') })
  return errors
})
const field = computed(() => subscriptionFormField(formError.value))
const failureMessage = computed(() => {
  if (!formError.value) return ''
  if (stale.value) return t('subscriptions.foundingEdit.stale')
  const key = subscriptionRefusalKey(formError.value)
  return key ? t(key) : saveErrorMessage(formError.value, t('errors.generic'), t('errors.saveUncertain'))
})
const mutation = useEditSubscription()
const saving = computed(() => mutation.isPending.value)
const off = computed(() => !hydrated.value || saving.value || !editable.value || stale.value)
const formEl = ref<HTMLElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)
let submitting = false
async function save() {
  if (off.value || submitting || !baseline.value || baseline.value.id !== id.value) return
  submitted.value = true
  if (summaryErrors.value.length) {
    await nextTick()
    const first = summaryErrors.value[0]
    if (formEl.value && first && focusFormField(formEl.value, first.field)) return
    summaryRef.value?.focus()
    return
  }
  if (!changed.value) return
  const body: SubscriptionEdit = { expected_revision: baseline.value.revision, reason: reason.value.trim() }
  if (normalizedLogin.value !== baseline.value.login) body.admin_login = normalizedLogin.value
  if (normalizedSlug.value !== baseline.value.slug) body.workspace_slug = normalizedSlug.value || null
  submitting = true
  formError.value = null
  try {
    await mutation.mutateAsync({ id: baseline.value.id, body })
    saved.value = true
    await navigateTo(backTo.value, { replace: true })
  } catch (error) {
    formError.value = error
    stale.value = error instanceof ApiError && error.status === 409 && (error.details as { reason?: string } | undefined)?.reason === 'revision_changed'
  } finally { submitting = false }
}
async function reload() {
  if (!hydrated.value || saving.value) return
  const answer = await query.refetch()
  if (!answer.error) loadDraft()
}
</script>

<template>
  <SharedRecordPage :title="t('subscriptions.foundingEdit.title')" :back-to="backTo" :back-label="subscription?.reference || t('subscriptions.recordTitle')">
    <SharedUnsavedChanges :dirty="dirty" guard-route-updates />
    <SharedForbiddenState v-if="!canManage" :description="t('subscriptions.errors.forbidden')" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="pageError" @retry="query.refetch()">
      <UAlert v-if="subscription && !editable" color="neutral" variant="subtle" :title="t('subscriptions.foundingEdit.unavailable')" :description="t(subscription.status === 'ended' ? 'subscriptions.errors.conflict.ended' : 'subscriptions.foundingEdit.delivered')" data-testid="subscriptions-edit-unavailable" />
      <form v-else-if="subscription" ref="formEl" class="liwan-form" novalidate @submit.prevent="save">
        <SharedErrorSummary ref="summaryRef" :title="t('subscriptions.form.errorSummary')" :errors="summaryErrors" />
        <UAlert v-if="formError && !field" role="alert" color="error" variant="subtle" :title="t('subscriptions.foundingEdit.saveError')" :description="failureMessage" data-testid="subscriptions-edit-error" />
        <SharedFormSection panel :title="t('subscriptions.form.admin')" :description="t('subscriptions.foundingEdit.description')">
          <div class="liwan-auto-grid liwan-field-grid">
            <UFormField data-field="subscriptions-edit-login" :label="t('subscriptions.foundingEdit.adminEmail')" name="subscriptions-edit-login" required :help="t('subscriptions.form.adminLoginHint')" :error="submitted && emailError ? t('subscriptions.form.adminLoginRequired') : field === 'admin_login' ? failureMessage : undefined">
              <UInput v-model="adminLogin" type="email" dir="ltr" class="w-full" :maxlength="100" :disabled="off" data-testid="subscriptions-edit-login" />
            </UFormField>
            <UFormField data-field="subscriptions-edit-slug" :label="t('subscriptions.form.workspaceSlug')" name="subscriptions-edit-slug" :help="t('subscriptions.foundingEdit.workspaceHint')" :error="submitted && slugError ? t('subscriptions.form.workspaceSlugInvalid') : field === 'workspace_slug' ? failureMessage : undefined">
              <UInput v-model="workspaceSlug" dir="ltr" class="w-full" :maxlength="30" autocapitalize="off" :spellcheck="false" :disabled="off" data-testid="subscriptions-edit-slug" />
            </UFormField>
            <UFormField class="liwan-span-full" data-field="subscriptions-edit-reason" :label="t('subscriptions.panels.reason')" name="subscriptions-edit-reason" required :help="t('subscriptions.panels.reasonHint')" :error="submitted && reasonError ? t('subscriptions.foundingEdit.reasonRequired') : field === 'reason' ? failureMessage : undefined">
              <UTextarea v-model="reason" class="w-full" :maxlength="SUBSCRIPTION_REASON_MAX" :disabled="off" data-testid="subscriptions-edit-reason" />
            </UFormField>
          </div>
        </SharedFormSection>
        <SharedFormActions>
          <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="saving" :label="t('app.cancel')" />
          <UButton v-if="stale" type="button" color="neutral" variant="outline" :disabled="!hydrated || saving" :label="t('subscriptions.foundingEdit.reload')" @click="reload" />
          <UButton type="submit" :disabled="off || !changed" :loading="saving" :label="t('app.saveChanges')" data-testid="subscriptions-edit-save" />
        </SharedFormActions>
      </form>
    </SharedPageState>
  </SharedRecordPage>
</template>

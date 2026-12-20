<script setup lang="ts">
import { CHANGE_REQUEST_MESSAGE_MAX, CHANGE_REQUEST_TOPICS, type ChangeRequestTopic } from '@liwan/commercial-contracts'
import { focusFormField } from '@liwan/ui/app/utils/formErrors'
import { lockedApplications } from '@/utils/lockedApplication'
import { CHANGE_REQUEST_SENT, changeRequestAction, changeRequestContent, changeRequestIssues, changeRequestPreset, changeRequestRefusalKey, emptyChangeRequestForm, idempotencyKey, refusalCode, type ChangeRequestField } from '@/utils/subscription'
import { useCustomerCapabilities, useSubscriptionApi } from '@/composables/useSubscription'
const { t, locale } = useI18n(); const route = useRoute(); const api = useSubscriptionApi(); const { can, canRequest, rootCompany } = useCustomerCapabilities(); const hydrated = useHydrated(); const { me } = useMe()
// A tenant asks the sales team for a change here; nothing is priced or applied. The control plane files the request as a lead
// under the signed-in tenant's customer, so the form carries no identity and no amount. A read-only account (trial ended, unpaid,
// cancelled) may send it too: it is the way back to sales.
const allowed = canRequest
// A branch session reads the subscription but asks nothing: name the root company instead of a generic refusal.
const rootRequired = computed(() => !allowed.value && can('subscription.read') && !rootCompany.value)
const apps = computed(() => lockedApplications(me.value))
const preset = changeRequestPreset(route.query)
const form = reactive({ ...emptyChangeRequestForm(), ...preset })
const initial = JSON.stringify(form)
const topicItems = computed(() => CHANGE_REQUEST_TOPICS.map(value => ({ value, label: t(`subscription.request.topics.${value}`) })))
const has = (topic: ChangeRequestTopic) => form.topics.includes(topic)
const lang = computed(() => locale.value.startsWith('ar') ? 'ar' as const : 'en' as const)
const content = computed(() => changeRequestContent({ ...form, appIds: form.appIds.filter(id => apps.value.some(app => app.appId === id)) }, lang.value))
const pending = ref(false); const sent = ref(false); const failure = ref<unknown>(null); const invalid = ref<ChangeRequestField[]>([])
const dirty = computed(() => !sent.value && JSON.stringify(form) !== initial)
const refusal = computed(() => failure.value ? changeRequestRefusalKey(failure.value) : null)
const fieldError = (field: ChangeRequestField) => invalid.value.includes(field) ? t(`subscription.request.invalid.${field}`) : undefined
const store = (): Storage | null => (import.meta.client ? window.sessionStorage : null)
// A field that changes is no longer the one that was refused; the refusal of the whole send stays until the next send.
watch(form, () => { invalid.value = [] }, { deep: true })
async function submit() {
  if (!hydrated.value || !allowed.value || pending.value || sent.value) return
  failure.value = null
  const body = content.value
  const issues = changeRequestIssues(body)
  if (issues.length) {
    invalid.value = issues
    await nextTick()
    if (typeof document !== 'undefined') focusFormField(document, issues[0]!)
    return
  }
  // Content that is sent again after a lost answer carries the same key; changed content gets a new one.
  const action = changeRequestAction(body)
  pending.value = true
  try {
    await api.requestChange({ idempotency_key: idempotencyKey(store(), action), ...body })
    sent.value = true
    api.done(action)
    await navigateTo(CHANGE_REQUEST_SENT, { replace: true })
  } catch (cause) {
    failure.value = cause
    // The same key met a different body (the answer of an earlier edit was lost): the next send starts a new request.
    if (refusalCode(cause) === 'idempotency_conflict') api.done(action)
  } finally { pending.value = false }
}
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedSettingsPage>
    <SubscriptionOverview />
  </SharedSettingsPage>
  <SharedCreatePanel :title="t('subscription.request.title')" :description="t('subscription.request.description')" back-to="/subscription">
    <SharedForbiddenState v-if="!allowed && !rootRequired" :description="t('subscription.request.askManager')" />
    <div v-else-if="rootRequired" class="space-y-3" data-testid="request-root-company-required">
      <UAlert color="warning" variant="subtle" role="status" :title="t('subscription.change.rootCompanyRequired')" />
      <UButton to="/subscription" color="neutral" variant="outline">{{ t('subscription.status.viewSubscription') }}</UButton>
    </div>
    <UForm v-else :state="form" class="liwan-form" method="post" novalidate data-testid="change-request-form" @submit="submit">
      <UAlert v-if="refusal" color="error" variant="subtle" role="alert" :title="t(refusal)" data-testid="request-error" />
      <SharedFormSection panel :title="t('subscription.request.what')" :description="t('subscription.request.whatHint')">
        <UFormField name="request-topics" data-field="topics" :label="t('subscription.request.topicsLabel')" required :error="fieldError('topics')">
          <UCheckboxGroup v-model="form.topics" :items="topicItems" :disabled="!hydrated || pending" data-testid="request-topics" />
        </UFormField>
        <UFormField v-if="has('apps') && apps.length" name="request-apps" data-field="app_ids" :label="t('subscription.request.appsLabel')" class="mt-(--liwan-gap-card)">
          <div class="grid gap-2 sm:grid-cols-2" data-testid="request-apps">
            <UCheckbox
              v-for="app in apps" :key="app.appId" :model-value="form.appIds.includes(app.appId)" :label="t(app.labelKey)" :disabled="!hydrated || pending"
              :data-testid="`request-app-${app.appId}`"
              @update:model-value="checked => form.appIds = checked ? [...form.appIds, app.appId] : form.appIds.filter(id => id !== app.appId)"
            />
          </div>
        </UFormField>
        <div v-if="has('users') || has('storage') || has('branches')" class="liwan-auto-grid mt-(--liwan-gap-card)">
          <UFormField v-if="has('users')" name="request-users" data-field="users" :label="t('subscription.request.users')" :help="t('subscription.request.optional')" :error="fieldError('users')">
            <UInputNumber v-model="form.users" :min="1" :max="100000" :disabled="!hydrated || pending" class="w-full" data-testid="request-users" />
          </UFormField>
          <UFormField v-if="has('storage')" name="request-storage" data-field="storage_gb" :label="t('subscription.request.storage')" :help="t('subscription.request.optional')" :error="fieldError('storage_gb')">
            <UInputNumber v-model="form.storageGb" :min="1" :max="100000" :disabled="!hydrated || pending" class="w-full" data-testid="request-storage" />
          </UFormField>
          <UFormField v-if="has('branches')" name="request-branches" data-field="extra_branches" :label="t('subscription.request.branches')" :help="t('subscription.request.optional')" :error="fieldError('extra_branches')">
            <UInputNumber v-model="form.extraBranches" :min="0" :max="1000" :disabled="!hydrated || pending" class="w-full" data-testid="request-branches" />
          </UFormField>
        </div>
      </SharedFormSection>
      <SharedFormSection panel :title="t('subscription.request.messageTitle')">
        <UFormField name="request-message" data-field="message" :label="t('subscription.request.message')" required :help="t('subscription.request.messageHint')" :error="fieldError('message')">
          <UTextarea id="request-message" v-model="form.message" :rows="5" :maxlength="CHANGE_REQUEST_MESSAGE_MAX" :disabled="!hydrated || pending" class="w-full" data-testid="request-message" />
          <p class="mt-1 text-end text-xs text-muted tabular-nums" aria-hidden="true">{{ form.message.length }} / {{ CHANGE_REQUEST_MESSAGE_MAX }}</p>
        </UFormField>
      </SharedFormSection>
      <SharedFormActions>
        <p class="basis-full text-xs text-muted sm:me-auto sm:basis-auto" data-testid="request-next">{{ t('subscription.request.next') }}</p>
        <UButton type="button" color="neutral" variant="outline" to="/subscription" class="flex-1 justify-center sm:flex-none" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="!hydrated || pending" :loading="pending" class="flex-1 justify-center sm:flex-none" :label="t('subscription.request.send')" data-testid="request-send" />
      </SharedFormActions>
    </UForm>
    <SharedUnsavedChanges :dirty="dirty" />
  </SharedCreatePanel>
</template>

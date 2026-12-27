<script setup lang="ts">
import type { IntegrationKeyBindingOption, IntegrationKeyKind, IntegrationKeyScope, IntegrationKeyScopeOption, IntegrationKeyWithValue } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useCreateIntegrationKey, useIntegrationKeyBindingOptions, useIntegrationKeyCustomerOptions } from '@/composables/useIntegrationKeys'
import { integrationErrorText } from '@/utils/integrationLabels'
import { chosenBindingModel, createBodyFor, integrationKeyScopeLabel, scopesForKind, serverFieldFor } from '@/utils/integrationKeys'
import IntegrationKeyValueReveal from './IntegrationKeyValueReveal.vue'

// The form of the create panel: a name, the kind, the scopes the installed applications offer, the record a key is bound
// to, the customer of a ticket key, the rate limit and, for a publishable key, the origins it may be used from. The same
// rules as the server run first (the contract's own schema); a server 422 names its field and shows beside it. After the
// create the value shows once, from this component's state only, and is gone when the panel closes.
// The fields this form draws an input for: a server error on any other field is shown at the form level.
const FORM_FIELDS: ReadonlySet<string> = new Set(['name', 'scopes', 'bound_record', 'customer_id', 'rate_limit_per_minute', 'allowed_origins'])
const props = defineProps<{ scopes: readonly IntegrationKeyScopeOption[]; backTo: string }>()
const emit = defineEmits<{ done: [] }>()
const { t, te } = useI18n()
const hydrated = useHydrated()
const create = useCreateIntegrationKey()
const idBase = useId()

const name = ref('')
const kind = ref<IntegrationKeyKind>('secret')
const chosen = ref<IntegrationKeyScope[]>([])
const boundRecordId = ref<number | undefined>(undefined)
// The chosen customer with its name, which stays visible while a search hides its row.
const customer = ref<IntegrationKeyBindingOption | null>(null)
const customerSearch = ref('')
const rateLimit = ref('60')
const originsText = ref('')
const fieldErrors = ref<Record<string, string>>({})
const failure = ref('')
const created = ref<IntegrationKeyWithValue | null>(null)

const publishable = computed(() => kind.value === 'publishable')
const offered = computed(() => scopesForKind(props.scopes, kind.value))
const bindingModel = computed(() => chosenBindingModel(props.scopes, chosen.value))
// The scope whose records the binding picker lists: the first chosen scope that needs a bound record.
const bindingScope = computed(() => (bindingModel.value && bindingModel.value !== 'conflict' ? props.scopes.find(option => chosen.value.includes(option.key) && option.binding_model)?.key ?? null : null))
const bindings = useIntegrationKeyBindingOptions(bindingScope)
const bindingItems = computed(() => (bindings.data.value?.items ?? []).map(item => ({ label: item.name, value: item.id })))
const customerScope = computed(() => props.scopes.find(option => chosen.value.includes(option.key) && option.needs_customer)?.key ?? null)
const customers = useIntegrationKeyCustomerOptions(customerScope, customerSearch)
const customerItems = computed(() => customers.data.value?.items ?? [])
const customerHidden = computed(() => customer.value !== null && !customerItems.value.some(item => item.id === customer.value?.id))
const scopeItems = computed(() => offered.value.map(option => ({ value: option.key, label: integrationKeyScopeLabel(option.key, t, te) })))
const kindItems = computed(() => (['secret', 'publishable'] as const).map(value => ({ value, label: t(`integrations.keys.kind.${value}`), description: t(`integrations.keys.kindHint.${value}`) })))
const busy = computed(() => !hydrated.value || create.isPending.value)
const dirty = computed(() => created.value === null && Boolean(name.value.trim() || chosen.value.length || originsText.value.trim()))

// A kind change drops the scopes the new kind may not hold, and the origins of a secret key.
watch(kind, () => {
  const allowed = new Set(offered.value.map(option => option.key))
  chosen.value = chosen.value.filter(scope => allowed.has(scope))
  if (!publishable.value) originsText.value = ''
})
// A binding belongs to the scope that named it; another scope starts with none chosen.
watch(bindingScope, () => { boundRecordId.value = undefined })
watch(customerScope, () => {
  customer.value = null
  customerSearch.value = ''
})
// The value is held here only: it is cleared when the form closes, and the mutation's own copy is dropped at once.
onBeforeUnmount(() => { created.value = null })

const fieldId = (field: string) => `${idBase}-${field}`
async function focusField(field: string) {
  await nextTick()
  document.getElementById(fieldId(field))?.focus()
}

async function submit() {
  if (busy.value) return
  failure.value = ''
  fieldErrors.value = {}
  const checked = createBodyFor({ name: name.value, kind: kind.value, scopes: chosen.value, boundRecordId: boundRecordId.value ?? null, customerId: customer.value?.id ?? null, rateLimit: rateLimit.value, originsText: originsText.value }, props.scopes)
  if ('errors' in checked) {
    fieldErrors.value = Object.fromEntries(Object.entries(checked.errors).map(([field, key]) => [field, t(`integrations.keys.errors.${key}`)]))
    await focusField(Object.keys(checked.errors)[0] ?? 'name')
    return
  }
  try {
    created.value = await create.mutateAsync(checked.body)
    create.reset()
  } catch (error) {
    const field = error instanceof ApiError ? serverFieldFor(error.field) : null
    const text = integrationErrorText(error, t)
    if (field && FORM_FIELDS.has(field)) {
      fieldErrors.value = { [field]: text }
      await focusField(field)
    } else failure.value = text
  }
}
</script>

<template>
  <div v-if="created" class="grid gap-4" data-testid="integration-key-created">
    <IntegrationKeyValueReveal :value="created.value" :title="t('integrations.keys.reveal.createdTitle', { name: created.key.name })" @done="emit('done')" />
  </div>
  <UForm v-else :state="{ name, kind }" class="liwan-form" method="post" :loading-auto="false" novalidate data-testid="integration-key-form" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedFormSection panel :title="t('integrations.keys.form.details')">
      <div class="grid gap-4">
        <UFormField :label="t('integrations.keys.form.name')" :description="t('integrations.keys.form.nameHint')" name="name" required :error="fieldErrors.name">
          <UInput :id="fieldId('name')" v-model="name" class="w-full" required :disabled="busy" data-testid="integration-key-name" />
        </UFormField>
        <UFormField :label="t('integrations.keys.form.kind')" name="kind" :error="fieldErrors.kind">
          <URadioGroup v-model="kind" :items="kindItems" :disabled="busy" data-testid="integration-key-kind" />
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('integrations.keys.form.access')" :description="t('integrations.keys.form.accessHint')">
      <div class="grid gap-4">
        <UFormField :label="t('integrations.keys.form.scopes')" name="scopes" required :error="fieldErrors.scopes">
          <UCheckboxGroup v-if="scopeItems.length" :id="fieldId('scopes')" v-model="chosen" :items="scopeItems" :disabled="busy" data-testid="integration-key-scopes" />
          <p v-else class="text-sm text-muted" data-testid="integration-key-no-scopes">{{ t('integrations.keys.form.noScopes') }}</p>
        </UFormField>
        <UFormField v-if="bindingScope" :label="t('integrations.keys.form.bound')" :description="t('integrations.keys.form.boundHint')" name="bound_record" required :error="fieldErrors.bound_record">
          <USelect :id="fieldId('bound_record')" v-model="boundRecordId" :items="bindingItems" :loading="bindings.isLoading.value" :placeholder="bindings.data.value && !bindingItems.length ? t('integrations.keys.form.noBindings') : t('integrations.keys.form.chooseBound')" class="w-full" :disabled="busy" data-testid="integration-key-bound" />
        </UFormField>
        <UFormField v-if="customerScope" :label="t('integrations.keys.form.customer')" :description="t('integrations.keys.form.customerHint')" name="customer_id" required :error="fieldErrors.customer_id">
          <SharedPickList
            :model-value="customer?.id ?? null"
            :items="customerItems"
            :loading="customers.isLoading.value"
            :error="customers.error.value"
            :disabled="busy"
            test-id="integration-key-customer-picker"
            :search-label="t('app.customerPicker.search')"
            :list-label="t('app.customerPicker.listLabel')"
            :empty-text="t('app.customerPicker.empty')"
            :aria-label="t('integrations.keys.form.customer')"
            @resolve="customer = $event"
            @update:search="customerSearch = $event"
            @retry="customers.refetch()"
          >
            <template #notice>
              <p v-if="customer && customerHidden" class="flex items-center gap-2 text-sm text-highlighted" data-testid="integration-key-customer-selected">
                <UIcon name="i-lucide-circle-check" class="size-4 text-primary" aria-hidden="true" />
                {{ t('app.customerPicker.selected', { name: customer.name }) }}
              </p>
            </template>
            <template #row="{ item }">
              <span class="min-w-0 flex-1 truncate text-sm font-medium text-highlighted">{{ item.name }}</span>
            </template>
          </SharedPickList>
        </UFormField>
      </div>
    </SharedFormSection>
    <SharedFormSection panel :title="t('integrations.keys.form.limits')">
      <div class="grid gap-4">
        <UFormField :label="t('integrations.keys.form.rateLimit')" :description="t('integrations.keys.form.rateLimitHint')" name="rate_limit_per_minute" required :error="fieldErrors.rate_limit_per_minute">
          <UInput :id="fieldId('rate_limit_per_minute')" v-model="rateLimit" type="number" inputmode="numeric" min="1" max="600" dir="ltr" class="w-full" :disabled="busy" data-testid="integration-key-rate" />
        </UFormField>
        <UFormField v-if="publishable" :label="t('integrations.keys.form.origins')" :description="t('integrations.keys.form.originsHint')" name="allowed_origins" required :error="fieldErrors.allowed_origins">
          <UTextarea :id="fieldId('allowed_origins')" v-model="originsText" dir="ltr" :rows="3" placeholder="https://www.example.com" class="w-full" :disabled="busy" data-testid="integration-key-origins" />
        </UFormField>
      </div>
    </SharedFormSection>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="integration-key-form-error" />
    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton :to="backTo" color="neutral" variant="outline" :disabled="create.isPending.value" :label="t('app.cancel')" />
        <UButton type="submit" color="primary" :disabled="busy || !scopeItems.length" :loading="create.isPending.value" :label="t('integrations.keys.form.submit')" data-testid="integration-key-submit" />
      </div>
    </SharedFormActions>
  </UForm>
</template>

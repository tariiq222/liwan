<script setup lang="ts">
import { useQuery } from '@tanstack/vue-query'
import { CustomerListSchema } from '@liwan/contracts'
import type { SetupTargetAccess } from '@/composables/setup/setupSteps'
import { customerKeys } from '@/composables/customers/customerKeys'
import { partyKindForm } from '@/composables/customers/customerPartyKind'
import { useCreateCustomer } from '@/composables/customers/useCustomers'
import { useCustomerSettings } from '@/composables/customers/useCustomerSettings'
import { saveErrorMessage } from '@/utils/formFeedback'

const props = defineProps<{
  access: SetupTargetAccess
  isSaas: boolean
  busy?: boolean
}>()
const emit = defineEmits<{
  done: []
  skip: []
  goApps: []
  navigate: []
}>()

const { t } = useI18n()
const { $api } = useApi()
const { can } = useAccess()
const hydrated = useHydrated()

const isOpen = computed(() => props.access.kind === 'open')
const canManageCustomers = computed(() => isOpen.value && can('customers.manage'))

const SETUP_CONTACTS_PREVIEW_LIMIT = 5

// Reactive queries gated by `isOpen`: never issue unauthorized customer requests when access is closed.
// Keep `limit` in the query key so this 5-row preview never collides with `/customers` page 1 (`limit: 25`),
// while staying under `customerKeys.list(...)` so `useCreateCustomer()` still invalidates it via `isCustomerListing`.
const customersQuery = useQuery({
  queryKey: customerKeys.list({ q: '', archived: false, page: 1, limit: SETUP_CONTACTS_PREVIEW_LIMIT }),
  enabled: isOpen,
  queryFn: () => $api('/api/v1/customers', {
    query: { limit: SETUP_CONTACTS_PREVIEW_LIMIT, offset: 0 },
    schema: CustomerListSchema,
  }),
})
const settingsQuery = useCustomerSettings(isOpen)
const createCustomer = useCreateCustomer()

const customerName = ref('')
const customerKind = ref<'company' | 'person'>('person')
const customerPhone = ref('')
const customerEmail = ref('')
const createError = ref('')
const createdName = ref('')

const partyKind = computed(() => (
  settingsQuery.data.value ? partyKindForm(settingsQuery.data.value.party_kinds, false) : null
))
const canChooseKind = computed(() => partyKind.value?.canChoose === true)
const effectiveIsCompany = computed(() => (
  canChooseKind.value ? customerKind.value === 'company' : (partyKind.value?.isCompany ?? false)
))

watch(partyKind, (value) => {
  if (!value) return
  if (!value.canChoose) customerKind.value = value.isCompany ? 'company' : 'person'
}, { immediate: true })

const kindItems = computed(() => [
  { value: 'company', label: t('setup.contacts.kindCompany') },
  { value: 'person', label: t('setup.contacts.kindPerson') },
])

const customers = computed(() => (customersQuery.data.value?.items ?? []).slice(0, 5))
const totalCustomers = computed(() => customersQuery.data.value?.total ?? 0)

const canSubmit = computed(() => (
  hydrated.value
  && canManageCustomers.value
  && partyKind.value !== null
  && !createCustomer.isPending.value
  && customerName.value.trim().length > 0
))

async function submitCustomer() {
  createError.value = ''
  createdName.value = ''
  if (!canSubmit.value || !partyKind.value) return
  try {
    const saved = await createCustomer.mutateAsync({
      name: customerName.value.trim(),
      is_company: effectiveIsCompany.value,
      ...(customerPhone.value.trim() ? { phone: customerPhone.value.trim() } : {}),
      ...(customerEmail.value.trim() ? { email: customerEmail.value.trim() } : {}),
    })
    createdName.value = saved.name
    customerName.value = ''
    customerPhone.value = ''
    customerEmail.value = ''
  } catch (cause) {
    createError.value = saveErrorMessage(cause, t('errors.generic'), t('errors.saveUncertain'))
  }
}
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-contacts">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.contacts.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.contacts.purpose') }}</p>
    </div>

    <template v-if="props.access.kind === 'open'">
      <!-- Inline quick-add customer form respecting tenant party_kinds -->
      <SharedPageState
        v-if="canManageCustomers"
        :loading="settingsQuery.isLoading.value"
        :error="settingsQuery.error.value"
        @retry="settingsQuery.refetch()"
      >
        <form
          v-if="partyKind"
          class="space-y-4 rounded-card border border-default bg-elevated/40 p-4"
          data-testid="setup-contacts-form"
          @submit.prevent="submitCustomer"
        >
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.contacts.quickAddTitle') }}</h4>
            <SharedSegmentedControl
              v-if="canChooseKind"
              :model-value="customerKind"
              :items="kindItems"
              :label="t('setup.contacts.kindLabel')"
              data-testid="setup-contacts-kind"
              @update:model-value="customerKind = $event as 'company' | 'person'"
            />
          </div>

          <div class="liwan-auto-grid gap-3">
            <UFormField name="customerName" :label="t('setup.contacts.nameLabel')" required>
              <UInput v-model="customerName" autocomplete="off" class="w-full" :disabled="!hydrated || createCustomer.isPending.value" data-testid="setup-contacts-name" />
            </UFormField>
            <UFormField name="customerPhone" :label="t('setup.contacts.phoneLabel')">
              <UInput v-model="customerPhone" type="tel" dir="ltr" autocomplete="off" class="w-full" placeholder="+9665XXXXXXXX" :disabled="!hydrated || createCustomer.isPending.value" data-testid="setup-contacts-phone" />
            </UFormField>
            <UFormField name="customerEmail" :label="t('setup.contacts.emailLabel')">
              <UInput v-model="customerEmail" type="email" dir="ltr" autocomplete="off" class="w-full" :disabled="!hydrated || createCustomer.isPending.value" data-testid="setup-contacts-email" />
            </UFormField>
          </div>

          <UAlert v-if="createError" color="error" variant="subtle" role="alert" icon="i-lucide-circle-alert" :title="createError" data-testid="setup-contacts-error" />
          <UAlert v-else-if="createdName" color="success" variant="subtle" role="status" icon="i-lucide-circle-check" :title="t('setup.contacts.added', { name: createdName })" data-testid="setup-contacts-added" />

          <div class="flex justify-end">
            <UButton
              type="submit"
              color="primary"
              size="sm"
              icon="i-lucide-plus"
              :label="t('setup.contacts.addAction')"
              :loading="createCustomer.isPending.value"
              :disabled="!canSubmit"
              data-testid="setup-contacts-submit"
            />
          </div>
        </form>
      </SharedPageState>

      <!-- Live customers preview -->
      <section class="space-y-2.5" data-testid="setup-contacts-list">
        <div class="flex items-center justify-between gap-2">
          <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.contacts.recentTitle') }}</h4>
          <span v-if="totalCustomers > 0" class="text-xs text-muted tabular-nums">
            {{ t('setup.contacts.totalCount', { count: totalCustomers }, totalCustomers) }}
          </span>
        </div>
        <SharedPageState :loading="customersQuery.isLoading.value" :error="customersQuery.error.value" @retry="customersQuery.refetch()">
          <ul v-if="customers.length" class="divide-y divide-default rounded-card border border-default bg-default">
            <li
              v-for="customer in customers"
              :key="customer.id"
              class="flex items-center justify-between gap-3 px-4 py-2.5"
              data-testid="setup-contacts-row"
            >
              <div class="min-w-0">
                <p class="truncate text-sm font-semibold text-highlighted">{{ customer.name }}</p>
                <p v-if="customer.phone || customer.email" class="truncate text-xs text-muted" dir="ltr">
                  {{ [customer.phone, customer.email].filter(Boolean).join(' · ') }}
                </p>
              </div>
              <SharedStatusBadge
                tone="neutral"
                size="sm"
                :label="customer.is_company ? t('setup.contacts.kindCompany') : t('setup.contacts.kindPerson')"
              />
            </li>
          </ul>
          <p v-else class="text-sm text-muted">{{ t('setup.contacts.empty') }}</p>
        </SharedPageState>
      </section>
    </template>

    <!-- Out of plan -->
    <SharedSubCard v-else-if="props.access.kind === 'feature'" data-testid="setup-contacts-feature">
      <div class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
        <div class="space-y-1">
          <p class="text-sm font-semibold text-highlighted">{{ t('setup.contacts.outOfPlanTitle') }}</p>
          <p class="text-sm text-muted">{{ t('setup.notes.feature') }}</p>
        </div>
        <UButton
          v-if="props.isSaas"
          type="button"
          color="neutral"
          variant="outline"
          :label="t('setup.channels.goToApps')"
          :disabled="!hydrated"
          @click="emit('goApps')"
        />
      </div>
    </SharedSubCard>

    <!-- Permission note -->
    <SharedSubCard v-else data-testid="setup-contacts-permission">
      <p class="text-sm text-muted">{{ t('setup.notes.permission') }}</p>
    </SharedSubCard>

    <div class="flex flex-wrap items-center justify-between gap-2 border-t border-default pt-4">
      <UButton
        v-if="props.access.kind === 'open'"
        :to="props.access.to"
        color="neutral"
        variant="ghost"
        size="sm"
        icon="i-lucide-external-link"
        :label="t('setup.steps.contacts.action')"
        @click="emit('navigate')"
      />
      <span v-else />
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          :label="t('setup.actions.skip')"
          :disabled="!hydrated || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-contacts-skip"
          @click="emit('skip')"
        />
        <UButton
          v-if="props.access.kind === 'open'"
          type="button"
          color="primary"
          :label="t('setup.actions.completeStep')"
          :loading="props.busy"
          :disabled="!hydrated || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-contacts-done"
          @click="emit('done')"
        />
      </div>
    </div>
  </div>
</template>

<script setup lang="ts">
import { useQueryClient } from '@tanstack/vue-query'
import SetupSarAmount from '@/components/setup/SetupSarAmount.vue'
import { useSubscriptionApi } from '@/composables/useSubscription'
import { findCadencePrice, useSetupCatalog, useSetupWizard } from '@/composables/setup/useSetupWizard'
import { fitStorageMb, refusalCode, refusalKey, storageOptions, usersOverCap } from '@/utils/subscription'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  backToApps: []
  navigate: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const api = useSubscriptionApi()
const queryClient = useQueryClient()
const {
  isSaas,
  canRead,
  canManage,
  catalog,
  subscription,
  plan,
  hasAppliedSubscription,
  trialDays,
  loading,
  failed,
  refetch,
} = useSetupCatalog()
const {
  selectedBundleIds,
  requestedUsers,
  requestedStorageMb,
  requestedExtraBranches,
  billingCadence,
  trialStarted,
} = useSetupWizard()

const startingTrial = ref(false)
const trialError = ref('')

const minUsers = computed(() => Math.max(1, plan.value?.included_users ?? 1))
const minBranches = computed(() => plan.value?.included_extra_branches ?? 0)
const storageMonthChoices = computed(() => (
  plan.value ? storageOptions(plan.value, plan.value.storage_prices as Parameters<typeof storageOptions>[1], { unit: 'month', count: 1 }) : []
))
const storageYearChoices = computed(() => (
  plan.value ? storageOptions(plan.value, plan.value.storage_prices as Parameters<typeof storageOptions>[1], { unit: 'year', count: 1 }) : []
))

watch([plan, subscription], ([currentPlan, currentSub]) => {
  if (!currentPlan) return
  const applied = currentSub?.applied
  if (requestedUsers.value === null) {
    const appliedUsers = Number(applied?.entitlement?.features?.['users.limit'] ?? 0)
    requestedUsers.value = Math.max(minUsers.value, appliedUsers || minUsers.value)
  } else {
    requestedUsers.value = Math.max(minUsers.value, requestedUsers.value)
  }
  if (requestedStorageMb.value === null) {
    const appliedStorage = Number(applied?.entitlement?.features?.['storage.limit_mb'] ?? 0)
    requestedStorageMb.value = fitStorageMb(storageMonthChoices.value, appliedStorage || (currentPlan.included_storage_mb ?? 0))
  } else if (storageMonthChoices.value.length) {
    requestedStorageMb.value = fitStorageMb(storageMonthChoices.value, requestedStorageMb.value)
  }
  if (requestedExtraBranches.value === null) {
    const appliedBranches = applied?.extra_branch_count ?? 0
    requestedExtraBranches.value = Math.max(minBranches.value, appliedBranches)
  } else {
    requestedExtraBranches.value = Math.max(minBranches.value, requestedExtraBranches.value)
  }
}, { immediate: true })

const users = computed({
  get: () => requestedUsers.value ?? minUsers.value,
  set: (value: number) => { requestedUsers.value = Math.max(minUsers.value, Number(value) || minUsers.value) },
})

const storageMb = computed({
  get: () => requestedStorageMb.value ?? storageMonthChoices.value[0]?.storageMb ?? 0,
  set: (value: number) => { requestedStorageMb.value = value },
})

const extraBranches = computed({
  get: () => requestedExtraBranches.value ?? minBranches.value,
  set: (value: number) => { requestedExtraBranches.value = Math.max(minBranches.value, Number(value) || minBranches.value) },
})

const overCap = computed(() => usersOverCap(users.value))

const baseMonth = computed(() => findCadencePrice(plan.value?.prices, 'month'))
const baseYear = computed(() => findCadencePrice(plan.value?.prices, 'year'))
const userMonth = computed(() => findCadencePrice(plan.value?.user_prices, 'month'))
const userYear = computed(() => findCadencePrice(plan.value?.user_prices, 'year'))
const branchMonth = computed(() => findCadencePrice(plan.value?.extra_branch_prices, 'month'))
const branchYear = computed(() => findCadencePrice(plan.value?.extra_branch_prices, 'year'))

const selectedStorageMonth = computed(() => storageMonthChoices.value.find(option => option.storageMb === storageMb.value) ?? null)
const selectedStorageYear = computed(() => storageYearChoices.value.find(option => option.storageMb === storageMb.value) ?? null)

const storageSelectItems = computed(() => storageMonthChoices.value.map(option => ({
  value: option.storageMb,
  label: option.extraMb === 0
    ? `${option.totalGb} ${t('subscription.change.gib')} · ${t('subscription.change.storageIncluded')}`
    : `${option.totalGb} ${t('subscription.change.gib')}`,
})))

const selectedBundles = computed(() => {
  const ids = new Set(selectedBundleIds.value)
  return (catalog.value?.bundles ?? []).filter(bundle => ids.has(bundle.id))
})

const extraUsersCount = computed(() => Math.max(0, users.value - minUsers.value))
const extraBranchesCount = computed(() => Math.max(0, extraBranches.value - minBranches.value))

const currencyMeta = computed(() => {
  const sample = baseMonth.value?.amount ?? userMonth.value?.amount ?? baseYear.value?.amount
  return {
    currency: sample?.currency ?? 'SAR',
    exponent: sample?.exponent ?? 2,
  }
})

const totalMonthMinor = computed(() => {
  if (!baseMonth.value && !userMonth.value) return null
  let minor = baseMonth.value?.amount.minor ?? 0
  for (const bundle of selectedBundles.value) {
    minor += findCadencePrice(bundle.prices, 'month')?.amount.minor ?? 0
  }
  minor += extraUsersCount.value * (userMonth.value?.amount.minor ?? 0)
  minor += selectedStorageMonth.value?.amount?.minor ?? 0
  minor += extraBranchesCount.value * (branchMonth.value?.amount.minor ?? 0)
  return minor
})

const totalYearMinor = computed(() => {
  if (!baseYear.value && !userYear.value) return null
  let minor = baseYear.value?.amount.minor ?? 0
  for (const bundle of selectedBundles.value) {
    minor += findCadencePrice(bundle.prices, 'year')?.amount.minor ?? 0
  }
  minor += extraUsersCount.value * (userYear.value?.amount.minor ?? 0)
  minor += selectedStorageYear.value?.amount?.minor ?? 0
  minor += extraBranchesCount.value * (branchYear.value?.amount.minor ?? 0)
  return minor
})

const canStartTrial = computed(() => (
  isSaas.value
  && canManage.value
  && !hasAppliedSubscription.value
  && !trialStarted.value
  && trialDays.value > 0
  && Boolean(plan.value)
))

const cadenceItems = computed(() => [
  { value: 'month', label: t('setup.pricing.monthly') },
  { value: 'year', label: t('setup.pricing.yearly') },
])

async function handleStartTrial() {
  if (!hydrated.value || startingTrial.value || !plan.value || overCap.value) return
  startingTrial.value = true
  trialError.value = ''
  try {
    await api.startTrial({
      kind: 'new',
      plan_revision_id: plan.value.id,
      bundle_revision_ids: selectedBundleIds.value,
      cadence: { unit: billingCadence.value, count: 1 },
      requested_extra_branches: extraBranches.value,
      requested_users: users.value,
      requested_storage_mb: storageMb.value,
      expected_subscription_revision: subscription.value?.revision ?? 0,
    })
    trialStarted.value = true
    await queryClient.invalidateQueries({ queryKey: ['setup', 'commercial-catalog'] })
    await queryClient.invalidateQueries({ queryKey: ['launcher', 'available-addons'] })
    await refreshNuxtData('me')
    emit('done')
  } catch (cause) {
    const key = refusalKey(refusalCode(cause))
    trialError.value = key ? t(key) : t('subscription.trial.startFailed')
  } finally {
    startingTrial.value = false
  }
}
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-capacity">
    <div class="space-y-1">
      <div class="flex flex-wrap items-center gap-2">
        <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.capacity.title') }}</h3>
        <SharedStatusBadge
          v-if="isSaas && trialDays > 0 && !hasAppliedSubscription"
          tone="success"
          size="sm"
          :label="t('setup.pricing.trialBadge', { days: trialDays })"
          data-testid="setup-capacity-trial-badge"
        />
      </div>
      <p class="text-sm text-muted">{{ t('setup.steps.capacity.purpose') }}</p>
    </div>

    <!-- Non-SaaS mode: cleanly hides commercial pricing per Rule R8 -->
    <template v-if="!isSaas">
      <SharedSubCard data-testid="setup-capacity-non-saas">
        <div class="flex items-start gap-3">
          <UIcon name="i-lucide-server" class="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
          <div class="space-y-1">
            <p class="text-sm font-semibold text-highlighted">{{ t('setup.capacity.nonSaasTitle') }}</p>
            <p class="text-sm text-muted">{{ t('setup.capacity.nonSaasDescription') }}</p>
          </div>
        </div>
      </SharedSubCard>
      <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
        <UButton color="neutral" variant="outline" :label="t('setup.actions.skip')" :disabled="!hydrated || props.busy" class="pointer-coarse:min-h-11" @click="emit('skip')" />
        <UButton color="primary" :label="t('setup.actions.continue')" :loading="props.busy" :disabled="!hydrated || props.busy" class="pointer-coarse:min-h-11" @click="emit('done')" />
      </div>
    </template>

    <!-- SaaS without subscription.read permission -->
    <template v-else-if="!canRead">
      <UAlert color="neutral" variant="subtle" icon="i-lucide-lock" :title="t('setup.notes.permission')" />
      <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
        <UButton color="neutral" variant="outline" :label="t('setup.actions.skip')" :disabled="!hydrated || props.busy" class="pointer-coarse:min-h-11" @click="emit('skip')" />
      </div>
    </template>

    <!-- SaaS live catalog capacity & combined summary -->
    <template v-else>
      <div v-if="loading && !plan" class="space-y-3" aria-busy="true" data-testid="setup-capacity-loading">
        <USkeleton class="h-20 rounded-card" />
        <USkeleton class="h-20 rounded-card" />
      </div>

      <SharedErrorState
        v-else-if="failed && !plan"
        :title="t('subscription.sectionError')"
        data-testid="setup-capacity-error"
        @retry="refetch"
      />

      <template v-else-if="plan">
        <UAlert
          v-if="hasAppliedSubscription || trialStarted"
          color="info"
          variant="subtle"
          icon="i-lucide-badge-check"
          :title="trialStarted ? t('setup.capacity.trialStartedTitle') : t('setup.capacity.existingSubTitle')"
          :description="trialStarted ? t('setup.capacity.trialStartedDescription') : t('setup.capacity.existingSubDescription')"
          data-testid="setup-capacity-existing-sub"
        >
          <template v-if="hasAppliedSubscription && canManage" #actions>
            <UButton
              to="/subscription/change"
              size="sm"
              color="neutral"
              variant="outline"
              :label="t('setup.capacity.openBilling')"
              data-testid="setup-capacity-open-billing"
              @click="emit('navigate')"
            />
          </template>
        </UAlert>

        <div class="grid gap-3">
          <!-- Users capacity -->
          <div class="flex flex-col gap-3 rounded-card border border-default bg-default p-4 sm:flex-row sm:items-center sm:justify-between" data-testid="setup-capacity-users">
            <div class="min-w-0 space-y-1">
              <p class="text-sm font-semibold text-highlighted">{{ t('subscription.change.users') }}</p>
              <p class="text-xs text-muted">{{ t('subscription.change.included', { count: minUsers }) }}</p>
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                <span v-if="userMonth" class="font-medium text-default">
                  <SetupSarAmount :minor="userMonth.amount.minor" :currency="userMonth.amount.currency" :exponent="userMonth.amount.exponent" :period="t('setup.capacity.perExtraUserMonth')" />
                </span>
                <span v-if="userYear" class="text-muted">
                  <SetupSarAmount :minor="userYear.amount.minor" :currency="userYear.amount.currency" :exponent="userYear.amount.exponent" :period="t('setup.capacity.perExtraUserYear')" />
                </span>
              </div>
              <p v-if="overCap" class="text-xs text-error">{{ t('subscription.change.usersCapNote') }}</p>
            </div>
            <UInputNumber
              v-model="users"
              :min="minUsers"
              :max="100"
              :disabled="!hydrated || !canManage || hasAppliedSubscription"
              class="w-full sm:w-36"
              data-testid="setup-capacity-users-input"
            />
          </div>

          <!-- Storage capacity -->
          <div class="flex flex-col gap-3 rounded-card border border-default bg-default p-4 sm:flex-row sm:items-center sm:justify-between" data-testid="setup-capacity-storage">
            <div class="min-w-0 space-y-1">
              <p class="text-sm font-semibold text-highlighted">{{ t('subscription.change.storage') }}</p>
              <p class="text-xs text-muted">{{ t('setup.capacity.storageIncludedHint', { gb: storageMonthChoices[0]?.totalGb ?? 0, unit: t('subscription.change.gib') }) }}</p>
              <div v-if="selectedStorageMonth && selectedStorageMonth.extraMb > 0" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                <span v-if="selectedStorageMonth.amount" class="font-medium text-default">
                  <SetupSarAmount :minor="selectedStorageMonth.amount.minor" :currency="selectedStorageMonth.amount.currency" :exponent="selectedStorageMonth.amount.exponent" :period="t('setup.pricing.perMonth')" />
                </span>
                <span v-if="selectedStorageYear?.amount" class="text-muted">
                  <SetupSarAmount :minor="selectedStorageYear.amount.minor" :currency="selectedStorageYear.amount.currency" :exponent="selectedStorageYear.amount.exponent" :period="t('setup.pricing.perYear')" />
                </span>
              </div>
              <p v-else class="text-xs text-muted">{{ t('subscription.change.perStorageNone') }}</p>
            </div>
            <USelect
              v-model="storageMb"
              :items="storageSelectItems"
              :disabled="!hydrated || !canManage || hasAppliedSubscription || !storageSelectItems.length"
              class="w-full sm:w-48"
              data-testid="setup-capacity-storage-select"
            />
          </div>

          <!-- Extra Branches capacity -->
          <div class="flex flex-col gap-3 rounded-card border border-default bg-default p-4 sm:flex-row sm:items-center sm:justify-between" data-testid="setup-capacity-branches">
            <div class="min-w-0 space-y-1">
              <p class="text-sm font-semibold text-highlighted">{{ t('subscription.change.branches') }}</p>
              <p class="text-xs text-muted">{{ t('subscription.change.includedBranches', { count: minBranches }, minBranches) }}</p>
              <div class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                <span v-if="branchMonth" class="font-medium text-default">
                  <SetupSarAmount :minor="branchMonth.amount.minor" :currency="branchMonth.amount.currency" :exponent="branchMonth.amount.exponent" :period="t('setup.capacity.perExtraBranchMonth')" />
                </span>
                <span v-if="branchYear" class="text-muted">
                  <SetupSarAmount :minor="branchYear.amount.minor" :currency="branchYear.amount.currency" :exponent="branchYear.amount.exponent" :period="t('setup.capacity.perExtraBranchYear')" />
                </span>
              </div>
            </div>
            <UInputNumber
              v-model="extraBranches"
              :min="minBranches"
              :disabled="!hydrated || !canManage || hasAppliedSubscription"
              class="w-full sm:w-36"
              data-testid="setup-capacity-branches-input"
            />
          </div>
        </div>

        <!-- Combined Live Summary (Apps from Step 2 + Capacity from Step 3) -->
        <section class="space-y-3 rounded-card border border-default bg-elevated/50 p-4" data-testid="setup-capacity-summary">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.capacity.summaryTitle') }}</h4>
            <UButton
              type="button"
              color="neutral"
              variant="ghost"
              size="xs"
              :label="t('setup.capacity.editApps')"
              :disabled="!hydrated"
              @click="emit('backToApps')"
            />
          </div>

          <div v-if="selectedBundles.length" class="flex flex-wrap gap-1.5">
            <SharedStatusBadge
              v-for="bundle in selectedBundles"
              :key="bundle.id"
              tone="primary"
              size="sm"
              :label="bundle.name"
            />
          </div>
          <p v-else class="text-xs text-muted">{{ t('setup.capacity.noSelectedApps') }}</p>

          <div class="grid gap-3 border-t border-default pt-3 sm:grid-cols-2">
            <div v-if="!hasAppliedSubscription && trialDays > 0" class="space-y-0.5" data-testid="setup-capacity-due-today">
              <p class="text-xs text-muted">{{ t('setup.capacity.dueToday') }}</p>
              <p class="font-display text-lg font-bold text-highlighted">
                <SetupSarAmount :minor="0" :currency="currencyMeta.currency" :exponent="currencyMeta.exponent" />
              </p>
              <p class="text-xs text-status-success-foreground">{{ t('setup.capacity.freeDuringTrial', { days: trialDays }) }}</p>
            </div>
            <div class="space-y-1" data-testid="setup-capacity-recurring-totals">
              <p class="text-xs text-muted">{{ !hasAppliedSubscription && trialDays > 0 ? t('setup.capacity.afterTrial') : t('setup.capacity.estimatedTotal') }}</p>
              <p v-if="totalMonthMinor !== null" class="text-sm font-semibold text-highlighted">
                <SetupSarAmount :minor="totalMonthMinor" :currency="currencyMeta.currency" :exponent="currencyMeta.exponent" :period="t('setup.pricing.perMonth')" />
              </p>
              <p v-if="totalYearMinor !== null" class="text-xs text-muted">
                <SetupSarAmount :minor="totalYearMinor" :currency="currencyMeta.currency" :exponent="currencyMeta.exponent" :period="t('setup.pricing.perYear')" />
              </p>
            </div>
          </div>

          <div v-if="canStartTrial" class="flex flex-wrap items-center justify-between gap-3 border-t border-default pt-3">
            <SharedSegmentedControl
              :model-value="billingCadence"
              :items="cadenceItems"
              :label="t('subscription.change.cadence')"
              @update:model-value="billingCadence = $event as 'month' | 'year'"
            />
            <UButton
              type="button"
              color="primary"
              :label="t('setup.capacity.startTrial', { days: trialDays })"
              :loading="startingTrial"
              :disabled="!hydrated || startingTrial || overCap"
              class="pointer-coarse:min-h-11"
              data-testid="setup-capacity-start-trial"
              @click="handleStartTrial"
            />
          </div>
        </section>

        <UAlert v-if="trialError" color="error" variant="subtle" role="alert" icon="i-lucide-circle-alert" :title="trialError" data-testid="setup-capacity-trial-error" />

        <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
          <UButton
            type="button"
            color="neutral"
            variant="outline"
            :label="t('setup.actions.skip')"
            :disabled="!hydrated || startingTrial || props.busy"
            class="pointer-coarse:min-h-11"
            data-testid="setup-capacity-skip"
            @click="emit('skip')"
          />
          <UButton
            type="button"
            :color="canStartTrial ? 'neutral' : 'primary'"
            :variant="canStartTrial ? 'outline' : 'solid'"
            :label="t('setup.actions.continue')"
            :loading="props.busy"
            :disabled="!hydrated || startingTrial || props.busy"
            class="pointer-coarse:min-h-11"
            data-testid="setup-capacity-done"
            @click="emit('done')"
          />
        </div>
      </template>
    </template>
  </div>
</template>

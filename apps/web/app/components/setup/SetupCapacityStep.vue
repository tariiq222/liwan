<script setup lang="ts">
import SetupSarAmount from '@/components/setup/SetupSarAmount.vue'
import { findCadencePrice, useSetupCatalog } from '@/composables/setup/useSetupWizard'
import { STORAGE_MB_PER_GB } from '@/utils/subscription'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  backToApps: []
  navigate: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const {
  isSaas,
  canRead,
  canManage,
  vendorSupport,
  catalog,
  subscription,
  plan,
  hasAppliedSubscription,
  loading,
  failed,
  refetch,
} = useSetupCatalog()

const minUsers = computed(() => Math.max(1, plan.value?.included_users ?? 1))
const minBranches = computed(() => plan.value?.included_extra_branches ?? 0)
const includedStorageMb = computed(() => plan.value?.included_storage_mb ?? 0)
const formatGb = (mb: number) => Number((mb / STORAGE_MB_PER_GB).toFixed(1))
const includedStorageGb = computed(() => formatGb(includedStorageMb.value))

const users = computed(() => {
  const appliedUsers = Number(subscription.value?.applied?.entitlement?.features?.['users.limit'] ?? 0)
  return appliedUsers > 0 ? appliedUsers : minUsers.value
})

const storageMb = computed(() => {
  const appliedStorage = Number(subscription.value?.applied?.entitlement?.features?.['storage.limit_mb'] ?? 0)
  return appliedStorage > 0 ? appliedStorage : includedStorageMb.value
})
const storageGb = computed(() => formatGb(storageMb.value))

const extraBranches = computed(() => {
  const appliedBranches = subscription.value?.applied?.extra_branch_count
  return typeof appliedBranches === 'number' ? appliedBranches : minBranches.value
})

const baseMonth = computed(() => findCadencePrice(plan.value?.prices, 'month'))
const baseYear = computed(() => findCadencePrice(plan.value?.prices, 'year'))
const userMonth = computed(() => findCadencePrice(plan.value?.user_prices, 'month'))
const userYear = computed(() => findCadencePrice(plan.value?.user_prices, 'year'))
const storageMonth = computed(() => findCadencePrice(plan.value?.storage_prices, 'month'))
const storageYear = computed(() => findCadencePrice(plan.value?.storage_prices, 'year'))
const branchMonth = computed(() => findCadencePrice(plan.value?.extra_branch_prices, 'month'))
const branchYear = computed(() => findCadencePrice(plan.value?.extra_branch_prices, 'year'))

const activeBundleIds = computed(() => subscription.value?.applied?.bundle_revision_ids ?? [])
const displayedBundles = computed(() => {
  const ids = new Set(activeBundleIds.value)
  return (catalog.value?.bundles ?? []).filter(bundle => ids.has(bundle.id))
})

const extraUsersCount = computed(() => Math.max(0, users.value - minUsers.value))
const extraStorageMb = computed(() => Math.max(0, storageMb.value - includedStorageMb.value))
const extraStorageGb = computed(() => extraStorageMb.value / STORAGE_MB_PER_GB)
const extraBranchesCount = computed(() => Math.max(0, extraBranches.value - minBranches.value))

const extraStorageMonthMinor = computed(() => (
  extraStorageMb.value > 0 && storageMonth.value ? Math.round(extraStorageGb.value * storageMonth.value.amount.minor) : null
))
const extraStorageYearMinor = computed(() => (
  extraStorageMb.value > 0 && storageYear.value ? Math.round(extraStorageGb.value * storageYear.value.amount.minor) : null
))

const currencyMeta = computed(() => {
  const sample = baseMonth.value?.amount ?? userMonth.value?.amount ?? baseYear.value?.amount ?? userYear.value?.amount
  return {
    currency: sample?.currency ?? 'SAR',
    exponent: sample?.exponent ?? 2,
  }
})

function computeRecurringTotal(unit: 'month' | 'year'): number | null {
  const base = unit === 'month' ? baseMonth.value : baseYear.value
  if (!base) return null
  let minor = base.amount.minor
  for (const bundle of displayedBundles.value) {
    const bundlePrice = findCadencePrice(bundle.prices, unit)
    if (!bundlePrice) return null
    minor += bundlePrice.amount.minor
  }
  if (extraUsersCount.value > 0) {
    const userPrice = unit === 'month' ? userMonth.value : userYear.value
    if (!userPrice) return null
    minor += extraUsersCount.value * userPrice.amount.minor
  }
  if (extraStorageMb.value > 0) {
    const extraStorageMinor = unit === 'month' ? extraStorageMonthMinor.value : extraStorageYearMinor.value
    if (extraStorageMinor === null) return null
    minor += extraStorageMinor
  }
  if (extraBranchesCount.value > 0) {
    const branchPrice = unit === 'month' ? branchMonth.value : branchYear.value
    if (!branchPrice) return null
    minor += extraBranchesCount.value * branchPrice.amount.minor
  }
  return minor
}

const totalMonthMinor = computed(() => computeRecurringTotal('month'))
const totalYearMinor = computed(() => computeRecurringTotal('year'))
const canContinue = computed(() => !isSaas.value || (canRead.value && Boolean(plan.value)))
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-capacity">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.capacity.title') }}</h3>
      <p v-if="!vendorSupport" class="text-sm text-muted">{{ t('setup.steps.capacity.purpose') }}</p>
    </div>

    <!-- Non-SaaS mode: cleanly hides commercial pricing per Rule R8 -->
    <SharedSubCard v-if="!isSaas" data-testid="setup-capacity-non-saas">
      <div class="flex items-start gap-3">
        <UIcon name="i-lucide-server" class="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
        <div class="space-y-1">
          <p class="text-sm font-semibold text-highlighted">{{ t('setup.capacity.nonSaasTitle') }}</p>
          <p class="text-sm text-muted">{{ t('setup.capacity.nonSaasDescription') }}</p>
        </div>
      </div>
    </SharedSubCard>

    <!-- SaaS without subscription.read permission -->
    <UAlert
      v-else-if="!canRead"
      color="neutral"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('setup.notes.permissionHolder', { holder: t('setup.steps.capacity.holder') })"
      data-testid="setup-capacity-no-permission"
    />

    <!-- SaaS live catalog capacity & combined summary -->
    <template v-else>
      <div v-if="loading && !plan" class="relative grid gap-3" role="status" :aria-label="t('app.loading')" aria-busy="true" data-testid="setup-capacity-loading">
        <div class="pointer-events-none absolute inset-0 z-1 flex items-center justify-center"><SharedSaduLoader decorative /></div>
        <USkeleton aria-hidden="true" class="opacity-30 h-20 rounded-card" />
        <USkeleton aria-hidden="true" class="opacity-30 h-20 rounded-card" />
      </div>

      <SharedErrorState
        v-else-if="failed && !plan"
        :title="t('subscription.sectionError')"
        data-testid="setup-capacity-error"
        @retry="refetch"
      />

      <SharedSubCard v-else-if="!plan" data-testid="setup-capacity-empty">
        <p class="text-sm text-muted">{{ t('subscription.change.empty') }}</p>
      </SharedSubCard>

      <template v-else>
        <SubscriptionSupportNotice v-if="vendorSupport" />
        <UAlert
          v-if="hasAppliedSubscription"
          color="info"
          variant="subtle"
          icon="i-lucide-badge-check"
          :title="t('setup.capacity.existingSubTitle')"
          :description="vendorSupport ? undefined : t('setup.capacity.existingSubDescription')"
          data-testid="setup-capacity-existing-sub"
        >
          <template v-if="canManage" #actions>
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
            </div>
            <p class="text-sm font-semibold text-highlighted tabular-nums sm:text-end" data-testid="setup-capacity-users-value">
              {{ t('setup.capacity.usersValue', { count: users }, users) }}
            </p>
          </div>

          <!-- Storage capacity -->
          <div class="flex flex-col gap-3 rounded-card border border-default bg-default p-4 sm:flex-row sm:items-center sm:justify-between" data-testid="setup-capacity-storage">
            <div class="min-w-0 space-y-1">
              <p class="text-sm font-semibold text-highlighted">{{ t('subscription.change.storage') }}</p>
              <p class="text-xs text-muted">{{ t('setup.capacity.storageIncludedHint', { gb: includedStorageGb, unit: t('subscription.change.gib') }) }}</p>
              <div v-if="extraStorageMb > 0" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-xs">
                <span v-if="extraStorageMonthMinor !== null && storageMonth" class="font-medium text-default">
                  <SetupSarAmount :minor="extraStorageMonthMinor" :currency="storageMonth.amount.currency" :exponent="storageMonth.amount.exponent" :period="t('setup.pricing.perMonth')" />
                </span>
                <span v-if="extraStorageYearMinor !== null && storageYear" class="text-muted">
                  <SetupSarAmount :minor="extraStorageYearMinor" :currency="storageYear.amount.currency" :exponent="storageYear.amount.exponent" :period="t('setup.pricing.perYear')" />
                </span>
              </div>
              <p v-else class="text-xs text-muted">{{ t('subscription.change.perStorageNone') }}</p>
            </div>
            <p class="text-sm font-semibold text-highlighted tabular-nums sm:text-end" data-testid="setup-capacity-storage-value">
              {{ t('setup.capacity.storageValue', { gb: storageGb, unit: t('subscription.change.gib') }) }}
            </p>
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
            <p class="text-sm font-semibold text-highlighted tabular-nums sm:text-end" data-testid="setup-capacity-branches-value">
              {{ t('setup.capacity.branchesValue', { count: extraBranches }, extraBranches) }}
            </p>
          </div>
        </div>

        <!-- Combined Live Summary (Apps + Capacity) -->
        <section class="space-y-3 rounded-card border border-default bg-elevated/50 p-4" data-testid="setup-capacity-summary">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.capacity.summaryTitle') }}</h4>
            <UButton
              v-if="!hasAppliedSubscription && !vendorSupport"
              type="button"
              color="neutral"
              variant="ghost"
              size="xs"
              :label="t('setup.capacity.editApps')"
              :disabled="!hydrated || Boolean(props.busy)"
              @click="emit('backToApps')"
            />
          </div>

          <div v-if="displayedBundles.length" class="flex flex-wrap gap-1.5" data-testid="setup-capacity-bundles">
            <SharedStatusBadge
              v-for="bundle in displayedBundles"
              :key="bundle.id"
              tone="primary"
              size="sm"
              :label="bundle.name"
            />
          </div>
          <p v-else-if="!vendorSupport" class="text-xs text-muted">{{ t('setup.capacity.noSelectedApps') }}</p>

          <div class="space-y-1 border-t border-default pt-3" data-testid="setup-capacity-recurring-totals">
            <p class="text-xs text-muted">{{ t('setup.capacity.estimatedTotal') }}</p>
            <p v-if="totalMonthMinor !== null" class="text-sm font-semibold text-highlighted">
              <SetupSarAmount :minor="totalMonthMinor" :currency="currencyMeta.currency" :exponent="currencyMeta.exponent" :period="t('setup.pricing.perMonth')" />
            </p>
            <p v-if="totalYearMinor !== null" class="text-xs text-muted">
              <SetupSarAmount :minor="totalYearMinor" :currency="currencyMeta.currency" :exponent="currencyMeta.exponent" :period="t('setup.pricing.perYear')" />
            </p>
          </div>
        </section>

        <div v-if="canManage && !vendorSupport && !hasAppliedSubscription" class="flex justify-start">
          <UButton
            to="/subscription"
            size="sm"
            color="neutral"
            variant="outline"
            :label="t('setup.steps.capacity.action')"
            data-testid="setup-capacity-open-subscription"
            @click="emit('navigate')"
          />
        </div>
      </template>
    </template>

    <!-- Always rendered so Skip stays available on catalog 503, empty plans, missing permission, or non-SaaS -->
    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        :label="t('setup.actions.skip')"
        :disabled="!hydrated || Boolean(props.busy)"
        class="pointer-coarse:min-h-11"
        data-testid="setup-capacity-skip"
        @click="emit('skip')"
      />
      <UButton
        v-if="canContinue"
        type="button"
        color="primary"
        :label="t('setup.actions.continue')"
        :loading="props.busy"
        :disabled="!hydrated || Boolean(props.busy)"
        class="pointer-coarse:min-h-11"
        data-testid="setup-capacity-done"
        @click="emit('done')"
      />
    </div>
  </div>
</template>

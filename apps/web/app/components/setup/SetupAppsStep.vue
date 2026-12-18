<script setup lang="ts">
import SetupSarAmount from '@/components/setup/SetupSarAmount.vue'
import { useAppCards } from '@/composables/useAppCards'
import { useAvailableAddons, type AvailableAddonModel } from '@/composables/useAvailableAddons'
import { useRailPins } from '@/composables/useRailPins'
import { findCadencePrice, useSetupCatalog, useSetupWizard } from '@/composables/setup/useSetupWizard'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  navigate: []
}>()

const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const { cards } = useAppCards({ assistant: false })
const { pins, toggle } = useRailPins(() => cards.value.filter(card => card.pinnable).map(card => card.id))
const { addons: availableAddons, loading: addonsLoading, failed: addonsFailed, refetch: refetchAddons } = useAvailableAddons()
const { isSaas, canRead, canManage, catalog, trialDays, hasAppliedSubscription, loading: catalogLoading, failed: catalogFailed, refetch: refetchCatalog } = useSetupCatalog()
const { selectedBundleIds, trialStarted, toggleBundle } = useSetupWizard()

const showCommercialAddons = computed(() => isSaas.value && canRead.value)
const commercialLoading = computed(() => addonsLoading.value || catalogLoading.value)
const commercialFailed = computed(() => addonsFailed.value || catalogFailed.value)
// Multi-select checkboxes feed Step 3's startTrial() builder only when the workspace has no applied subscription yet.
// Once a subscription (or signup trial) is already applied, adding an add-on opens /subscription/change?add=<bundleId>.
const canSelectForTrial = computed(() => (
  showCommercialAddons.value
  && canManage.value
  && !hasAppliedSubscription.value
  && !trialStarted.value
  && trialDays.value > 0
))

function retryCommercial() {
  void Promise.all([refetchAddons(), refetchCatalog()])
}

const descriptionOf = (id: string) => (te(`launcher.apps.${id}.description`) ? t(`launcher.apps.${id}.description`) : '')

const addonTitle = (addon: AvailableAddonModel) => (
  addon.labelKey && te(addon.labelKey)
    ? t(addon.labelKey)
    : (locale.value.startsWith('ar') ? addon.nameAr : addon.nameEn)
)

const addonDescription = (addon: AvailableAddonModel) => (
  addon.descriptionKey && te(addon.descriptionKey)
    ? t(addon.descriptionKey)
    : addon.fallbackDescription
)

const bundlesById = computed(() => new Map((catalog.value?.bundles ?? []).map(bundle => [bundle.id, bundle])))

function addonPrices(addon: AvailableAddonModel) {
  const bundle = bundlesById.value.get(addon.bundleId)
  const monthly = findCadencePrice(bundle?.prices, 'month')
    ?? (addon.primaryPrice.cadence.unit === 'month' ? addon.primaryPrice : addon.secondaryPrice?.cadence.unit === 'month' ? addon.secondaryPrice : null)
  const yearly = findCadencePrice(bundle?.prices, 'year')
    ?? (addon.primaryPrice.cadence.unit === 'year' ? addon.primaryPrice : addon.secondaryPrice?.cadence.unit === 'year' ? addon.secondaryPrice : null)
  return { monthly, yearly }
}

const selectedAddons = computed(() => availableAddons.value.filter(addon => selectedBundleIds.value.includes(addon.bundleId)))

function subtotalFor(unit: 'month' | 'year') {
  if (!selectedAddons.value.length) return null
  let minor = 0
  let currency = 'SAR'
  let exponent = 2
  for (const addon of selectedAddons.value) {
    const price = unit === 'month' ? addonPrices(addon).monthly : addonPrices(addon).yearly
    if (!price) return null
    minor += price.amount.minor
    currency = price.amount.currency
    exponent = price.amount.exponent
  }
  return { minor, currency, exponent }
}

const subtotalMonthly = computed(() => subtotalFor('month'))
const subtotalYearly = computed(() => subtotalFor('year'))
</script>

<template>
  <div class="flex flex-col gap-6" data-testid="setup-step-panel-apps">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.apps.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.apps.purpose') }}</p>
    </div>

    <!-- Active / Included Workspace Apps & Sidebar Pinning -->
    <section class="space-y-3" data-testid="setup-apps-included">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.apps.includedTitle') }}</h4>
        <span class="text-xs text-muted">{{ t('setup.apps.pinHint') }}</span>
      </div>

      <div v-if="cards.length" class="grid gap-2.5 sm:grid-cols-2">
        <div
          v-for="card in cards"
          :key="card.id"
          :data-app="card.id"
          class="flex min-w-0 items-center gap-3 rounded-card border border-default bg-default p-3"
          data-testid="setup-app-card"
        >
          <span class="liwan-app-tile size-10 shrink-0" aria-hidden="true">
            <UIcon :name="card.icon" class="size-5" />
          </span>
          <div class="min-w-0 flex-1">
            <p class="truncate text-sm font-semibold text-highlighted">{{ t(card.labelKey) }}</p>
            <p v-if="descriptionOf(card.id)" class="truncate text-xs text-muted">{{ descriptionOf(card.id) }}</p>
          </div>
          <UButton
            v-if="card.pinnable"
            size="xs"
            color="neutral"
            :variant="pins.includes(card.id) ? 'soft' : 'outline'"
            :icon="pins.includes(card.id) ? 'i-lucide-pin' : 'i-lucide-pin-off'"
            :label="pins.includes(card.id) ? t('setup.apps.pinned') : t('setup.apps.pin')"
            :aria-pressed="pins.includes(card.id)"
            :disabled="!hydrated"
            :data-testid="`setup-app-pin-${card.id}`"
            @click="toggle(card.id)"
          />
          <SharedStatusBadge v-else tone="neutral" size="sm" :label="t('setup.apps.includedBadge')" />
        </div>
      </div>
      <p v-else class="text-sm text-muted">{{ t('setup.apps.noActiveApps') }}</p>
    </section>

    <!-- SaaS Paid Add-on Apps (hidden cleanly in non_saas per Rule R8) -->
    <section v-if="showCommercialAddons" class="space-y-3 border-t border-default pt-5" data-testid="setup-apps-addons">
      <div class="flex flex-wrap items-center justify-between gap-2">
        <div class="flex flex-wrap items-center gap-2">
          <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.apps.addonsTitle') }}</h4>
          <SharedStatusBadge
            v-if="trialDays > 0 && !hasAppliedSubscription && !trialStarted"
            tone="success"
            size="sm"
            :label="t('setup.pricing.trialBadge', { days: trialDays })"
            data-testid="setup-apps-trial-badge"
          />
        </div>
        <span class="text-xs text-muted">{{ t('setup.apps.addonsSubtitle') }}</span>
      </div>

      <div v-if="commercialLoading && !availableAddons.length" class="grid gap-3 sm:grid-cols-2" aria-busy="true" data-testid="setup-apps-addons-loading">
        <USkeleton v-for="i in 2" :key="i" class="h-24 rounded-card" />
      </div>

      <SharedErrorState
        v-else-if="commercialFailed && !availableAddons.length"
        :title="t('subscription.sectionError')"
        data-testid="setup-apps-addons-error"
        @retry="retryCommercial"
      />

      <p v-else-if="!availableAddons.length" class="text-sm text-muted" data-testid="setup-apps-no-addons">
        {{ t('setup.apps.allAddonsActive') }}
      </p>

      <!-- Fresh SaaS tenant with trial available: multi-select add-ons feeding Step 3 -->
      <div v-else-if="canSelectForTrial" class="grid gap-3 sm:grid-cols-2" data-testid="setup-apps-trial-selector">
        <label
          v-for="addon in availableAddons"
          :key="addon.bundleId"
          :data-app="addon.appId"
          class="flex cursor-pointer items-start gap-3 rounded-card border p-3.5 transition-colors motion-reduce:transition-none"
          :class="selectedBundleIds.includes(addon.bundleId)
            ? 'border-primary bg-primary/5'
            : 'border-default bg-default hover:bg-elevated/40'"
          :data-testid="`setup-addon-${addon.appId}`"
        >
          <UCheckbox
            :model-value="selectedBundleIds.includes(addon.bundleId)"
            :disabled="!hydrated || Boolean(props.busy)"
            class="mt-1 shrink-0"
            @update:model-value="toggleBundle(addon.bundleId)"
          />
          <span class="liwan-app-tile size-10 shrink-0" aria-hidden="true">
            <UIcon :name="addon.icon" class="size-5" />
          </span>
          <div class="min-w-0 flex-1 space-y-1">
            <p class="text-sm font-semibold text-highlighted">{{ addonTitle(addon) }}</p>
            <p v-if="addonDescription(addon)" class="line-clamp-2 text-xs text-muted">{{ addonDescription(addon) }}</p>
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs" data-testid="setup-addon-prices">
              <span v-if="addonPrices(addon).monthly" class="font-semibold text-highlighted">
                <SetupSarAmount
                  :minor="addonPrices(addon).monthly!.amount.minor"
                  :currency="addonPrices(addon).monthly!.amount.currency"
                  :exponent="addonPrices(addon).monthly!.amount.exponent"
                  :period="t('setup.pricing.perMonth')"
                />
              </span>
              <span v-if="addonPrices(addon).yearly" class="text-muted">
                <SetupSarAmount
                  :minor="addonPrices(addon).yearly!.amount.minor"
                  :currency="addonPrices(addon).yearly!.amount.currency"
                  :exponent="addonPrices(addon).yearly!.amount.exponent"
                  :period="t('setup.pricing.perYear')"
                />
              </span>
            </div>
          </div>
        </label>
      </div>

      <!-- Existing applied subscription (including signup trial) or read-only viewer: direct link to /subscription/change?add=<bundleId> -->
      <div v-else class="grid gap-3 sm:grid-cols-2" data-testid="setup-apps-upgrade-list">
        <article
          v-for="addon in availableAddons"
          :key="addon.bundleId"
          :data-app="addon.appId"
          class="flex items-start gap-3 rounded-card border border-default bg-default p-3.5"
          :data-testid="`setup-addon-${addon.appId}`"
        >
          <span class="liwan-app-tile size-10 shrink-0" aria-hidden="true">
            <UIcon :name="addon.icon" class="size-5" />
          </span>
          <div class="min-w-0 flex-1 space-y-1">
            <p class="text-sm font-semibold text-highlighted">{{ addonTitle(addon) }}</p>
            <p v-if="addonDescription(addon)" class="line-clamp-2 text-xs text-muted">{{ addonDescription(addon) }}</p>
            <div class="flex flex-wrap items-center gap-x-3 gap-y-1 pt-1 text-xs" data-testid="setup-addon-prices">
              <span v-if="addonPrices(addon).monthly" class="font-semibold text-highlighted">
                <SetupSarAmount
                  :minor="addonPrices(addon).monthly!.amount.minor"
                  :currency="addonPrices(addon).monthly!.amount.currency"
                  :exponent="addonPrices(addon).monthly!.amount.exponent"
                  :period="t('setup.pricing.perMonth')"
                />
              </span>
              <span v-if="addonPrices(addon).yearly" class="text-muted">
                <SetupSarAmount
                  :minor="addonPrices(addon).yearly!.amount.minor"
                  :currency="addonPrices(addon).yearly!.amount.currency"
                  :exponent="addonPrices(addon).yearly!.amount.exponent"
                  :period="t('setup.pricing.perYear')"
                />
              </span>
            </div>
            <p v-if="!canManage" class="pt-1 text-xs text-muted">{{ t('subscription.addons.readOnlyHint') }}</p>
          </div>
          <UButton
            v-if="canManage"
            :to="{ path: '/subscription/change', query: { add: addon.bundleId } }"
            size="xs"
            color="neutral"
            variant="outline"
            icon="i-lucide-plus"
            :label="t('launcher.available.addShort')"
            :aria-label="`${t('launcher.available.addAction')}: ${addonTitle(addon)}`"
            :disabled="!hydrated"
            :data-testid="`setup-addon-upgrade-${addon.appId}`"
            @click="emit('navigate')"
          />
        </article>
      </div>

      <!-- Live Add-on Subtotal (only while building a fresh trial selection) -->
      <div
        v-if="canSelectForTrial && selectedAddons.length > 0"
        class="flex flex-wrap items-center justify-between gap-3 rounded-card border border-default bg-elevated/60 px-4 py-3"
        data-testid="setup-apps-subtotal"
      >
        <div class="space-y-0.5">
          <p class="text-sm font-semibold text-highlighted">
            {{ t('setup.apps.selectedCount', { count: selectedAddons.length }, selectedAddons.length) }}
          </p>
          <p class="text-xs text-muted">{{ t('setup.apps.capacityNextHint') }}</p>
        </div>
        <div class="flex flex-wrap items-center gap-4 text-sm">
          <div v-if="subtotalMonthly" class="font-semibold text-highlighted">
            <SetupSarAmount
              :minor="subtotalMonthly.minor"
              :currency="subtotalMonthly.currency"
              :exponent="subtotalMonthly.exponent"
              :period="t('setup.pricing.perMonth')"
            />
          </div>
          <div v-if="subtotalYearly" class="text-muted">
            <SetupSarAmount
              :minor="subtotalYearly.minor"
              :currency="subtotalYearly.currency"
              :exponent="subtotalYearly.exponent"
              :period="t('setup.pricing.perYear')"
            />
          </div>
        </div>
      </div>
    </section>

    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        :label="t('setup.actions.skip')"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-apps-skip"
        @click="emit('skip')"
      />
      <UButton
        type="button"
        color="primary"
        :label="t('setup.actions.continue')"
        :loading="props.busy"
        :disabled="!hydrated || props.busy"
        class="pointer-coarse:min-h-11"
        data-testid="setup-apps-done"
        @click="emit('done')"
      />
    </div>
  </div>
</template>

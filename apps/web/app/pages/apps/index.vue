<script setup lang="ts">
import HomeSection from '@/components/home/HomeSection.vue'
import LauncherAddonRow from '@/components/launcher/LauncherAddonRow.vue'
import LauncherRow from '@/components/launcher/LauncherRow.vue'
import { useAppCards } from '@/composables/useAppCards'
import { useAvailableAddons } from '@/composables/useAvailableAddons'
import { useRailPins } from '@/composables/useRailPins'

// Every application the user may open, in two groups: the ones included with the platform and the specialised add-ons.
// In SaaS, authorised readers also see sellable add-ons not yet owned from the live commercial catalog.
// Pinning puts an application in the sidebar; finding one by name is the command palette's job, not this page's.
const { t, te } = useI18n()
const { cards } = useAppCards({ assistant: true })
const { addons: availableAddons, planOverrides, canManage, vendorSupport, loading: addonsLoading, failed: addonsFailed, refetch: refetchAddons } = useAvailableAddons()
const { pins, toggle } = useRailPins(() => cards.value.filter(card => card.pinnable).map(card => card.id))
const hydrated = useHydrated()

const classifiedCards = computed(() => cards.value.map(card => {
  const plan = planOverrides.value.get(card.id) ?? card.plan
  return plan === card.plan ? card : { ...card, plan }
}))
const descriptionOf = (id: string) => (te(`launcher.apps.${id}.description`) ? t(`launcher.apps.${id}.description`) : undefined)

const groups = computed(() => (['included', 'addon'] as const)
  .map(plan => ({ plan, cards: classifiedCards.value.filter(card => card.plan === plan) }))
  .filter(group => group.cards.length > 0))

</script>

<template>
  <SharedPageContainer data-testid="apps-page">
    <SharedPageHeader
      :title="t('launcher.title')" :description="t('launcher.subtitle')" icon="i-lucide-layout-grid"
    />

    <SharedEmptyState v-if="!cards.length && !availableAddons.length && !addonsLoading && !addonsFailed" icon="i-lucide-layout-grid" bordered :title="t('home.empty')" data-testid="apps-empty" />
    <HomeSection v-for="group in groups" :key="group.plan" mark="diamond" :title="t(`launcher.${group.plan}.title`)" :subtitle="t(`launcher.${group.plan}.subtitle`)" :data-testid="`apps-${group.plan}`">
      <div class="grid gap-2 sm:grid-cols-2 sm:gap-(--liwan-gap-card) lg:grid-cols-3">
        <LauncherRow
          v-for="card in group.cards"
          :key="card.id"
          :card="card"
          :description="descriptionOf(card.id)"
          :pinned="pins.includes(card.id)"
          :pin-pending="!hydrated"
          @toggle-pin="toggle(card.id)"
        />
      </div>
    </HomeSection>
    <HomeSection v-if="availableAddons.length || addonsLoading || addonsFailed" mark="diamond" :title="t('launcher.available.title')" :subtitle="vendorSupport ? undefined : t('launcher.available.subtitle')" data-testid="apps-available">
      <div v-if="addonsLoading && !availableAddons.length" class="relative grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:grid-cols-3" role="status" :aria-label="t('app.loading')" aria-busy="true" data-testid="apps-available-loading">
        <div class="pointer-events-none absolute inset-0 z-1 flex items-center justify-center"><SharedSaduLoader decorative /></div>
        <USkeleton v-for="i in 2" :key="i" aria-hidden="true" class="opacity-30 h-20 rounded-card" />
      </div>
      <SharedErrorState v-else-if="addonsFailed && !availableAddons.length" :title="t('subscription.sectionError')" data-testid="apps-available-error" @retry="refetchAddons" />
      <div v-else class="grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:grid-cols-3">
        <LauncherAddonRow
          v-for="addon in availableAddons"
          :key="addon.bundleId"
          :addon="addon"
          :can-manage="canManage"
          :vendor-support="vendorSupport"
          :action-pending="!hydrated"
        />
      </div>
    </HomeSection>
  </SharedPageContainer>
</template>

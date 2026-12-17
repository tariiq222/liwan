<script setup lang="ts">
import HomeSection from '@/components/home/HomeSection.vue'
import LauncherAddonRow from '@/components/launcher/LauncherAddonRow.vue'
import LauncherRow from '@/components/launcher/LauncherRow.vue'
import { useAppCards } from '@/composables/useAppCards'
import { useAvailableAddons } from '@/composables/useAvailableAddons'
import { useRailPins } from '@/composables/useRailPins'

// Every application the user may open, in two groups: the ones included with the platform and the specialised add-ons.
// In SaaS, authorised readers also see sellable add-ons not yet owned from the live commercial catalog.
// Pinning puts an application in the sidebar; the inline toolbar filters this directory by name, description or pin state.
const { t, te } = useI18n()
const { cards } = useAppCards({ assistant: true })
const { addons: availableAddons, planOverrides, canManage, loading: addonsLoading, failed: addonsFailed, refetch: refetchAddons } = useAvailableAddons()
const { pins, toggle } = useRailPins(() => cards.value.filter(card => card.pinnable).map(card => card.id))
const hydrated = useHydrated()

type AppFilterMode = 'all' | 'pinned'
const search = ref('')
const filterMode = ref<AppFilterMode>('all')
const filterItems = computed(() => [
  { value: 'all', label: t('launcher.filter.all') },
  { value: 'pinned', label: t('launcher.filter.pinned') },
])
const normalizedSearch = computed(() => search.value.trim().toLocaleLowerCase())
const activeFilterCount = computed(() => (normalizedSearch.value ? 1 : 0) + (filterMode.value === 'pinned' ? 1 : 0))

function clearFilters() {
  search.value = ''
  filterMode.value = 'all'
}

const classifiedCards = computed(() => cards.value.map(card => {
  const plan = planOverrides.value.get(card.id) ?? card.plan
  return plan === card.plan ? card : { ...card, plan }
}))
const descriptionOf = (id: string) => (te(`launcher.apps.${id}.description`) ? t(`launcher.apps.${id}.description`) : undefined)

const filteredCards = computed(() => classifiedCards.value.filter((card) => {
  if (filterMode.value === 'pinned' && !pins.value.includes(card.id)) return false
  if (!normalizedSearch.value) return true
  const label = t(card.labelKey).toLocaleLowerCase()
  const description = (descriptionOf(card.id) ?? '').toLocaleLowerCase()
  return label.includes(normalizedSearch.value) || description.includes(normalizedSearch.value)
}))

const groups = computed(() => (['included', 'addon'] as const)
  .map(plan => ({ plan, cards: filteredCards.value.filter(card => card.plan === plan) }))
  .filter(group => group.cards.length > 0))

const filteredAvailableAddons = computed(() => {
  if (filterMode.value === 'pinned') return []
  if (!normalizedSearch.value) return availableAddons.value
  return availableAddons.value.filter((addon) => {
    const label = addon.labelKey && te(addon.labelKey) ? t(addon.labelKey).toLocaleLowerCase() : ''
    const description = addon.descriptionKey && te(addon.descriptionKey) ? t(addon.descriptionKey).toLocaleLowerCase() : addon.fallbackDescription.toLocaleLowerCase()
    return addon.nameAr.toLocaleLowerCase().includes(normalizedSearch.value)
      || addon.nameEn.toLocaleLowerCase().includes(normalizedSearch.value)
      || label.includes(normalizedSearch.value)
      || description.includes(normalizedSearch.value)
  })
})

const showAvailableSection = computed(() => (
  filterMode.value === 'all' && (filteredAvailableAddons.value.length > 0 || (!normalizedSearch.value && (addonsLoading.value || addonsFailed.value)))
))
const showNoMatches = computed(() => (
  activeFilterCount.value > 0 && groups.value.length === 0 && filteredAvailableAddons.value.length === 0
))
</script>

<template>
  <SharedPageContainer data-testid="apps-page">
    <SharedPageHeader
      :title="t('launcher.title')" :description="t('launcher.subtitle')" icon="i-lucide-layout-grid"
    />

    <SharedFilterBar
      v-if="cards.length || availableAddons.length"
      inline
      :active-count="activeFilterCount"
      :clear-label="t('search.clear')"
      data-testid="apps-toolbar"
      @clear="clearFilters"
    >
      <template #scope>
        <SharedSegmentedControl
          :model-value="filterMode"
          :items="filterItems"
          :label="t('launcher.filter.label')"
          :disabled="!hydrated" class="shrink-0"
          data-testid="apps-filter"
          @update:model-value="filterMode = ($event === 'pinned' ? 'pinned' : 'all')"
        />
      </template>
      <UInput
        v-model="search"
        data-shortcut-search
        icon="i-lucide-search"
        class="flex-1 min-w-0 sm:flex-none sm:w-72"
        :placeholder="t('launcher.searchPlaceholder')"
        :aria-label="t('launcher.searchPlaceholder')"
        :disabled="!hydrated"
        data-testid="apps-search"
      />
    </SharedFilterBar>
    <SharedEmptyState v-if="!cards.length && !availableAddons.length && !addonsLoading && !addonsFailed" icon="i-lucide-layout-grid" bordered :title="t('home.empty')" data-testid="apps-empty" />
    <SharedEmptyState
      v-else-if="showNoMatches"
      icon="i-lucide-search-x"
      bordered
      :title="t('launcher.noMatches')"
      :description="t('launcher.noMatchesHint')"
      data-testid="apps-no-matches"
    >
      <template #action>
        <UButton type="button" color="neutral" variant="outline" size="sm" :disabled="!hydrated" :label="t('search.clear')" data-testid="apps-clear-filter" @click="clearFilters" />
      </template>
    </SharedEmptyState>
    <HomeSection v-for="group in groups" :key="group.plan" mark="diamond" :title="t(`launcher.${group.plan}.title`)" :subtitle="t(`launcher.${group.plan}.subtitle`)" :data-testid="`apps-${group.plan}`">
      <div class="grid gap-2 sm:grid-cols-2 sm:gap-(--liwan-gap-card) lg:grid-cols-3 xl:grid-cols-4">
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
    <HomeSection v-if="showAvailableSection" mark="diamond" :title="t('launcher.available.title')" :subtitle="t('launcher.available.subtitle')" data-testid="apps-available">
      <div v-if="addonsLoading && !availableAddons.length" class="grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:grid-cols-3" aria-busy="true" data-testid="apps-available-loading">
        <USkeleton v-for="i in 2" :key="i" class="h-20 rounded-card" />
      </div>
      <SharedErrorState v-else-if="addonsFailed && !availableAddons.length" :title="t('subscription.sectionError')" data-testid="apps-available-error" @retry="refetchAddons" />
      <div v-else class="grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:grid-cols-3">
        <LauncherAddonRow
          v-for="addon in filteredAvailableAddons"
          :key="addon.bundleId"
          :addon="addon"
          :can-manage="canManage"
          :action-pending="!hydrated"
        />
      </div>
    </HomeSection>
  </SharedPageContainer>
</template>

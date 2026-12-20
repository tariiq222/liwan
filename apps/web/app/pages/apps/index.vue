<script setup lang="ts">
import HomeSection from '@/components/home/HomeSection.vue'
import LauncherLockedRow from '@/components/launcher/LauncherLockedRow.vue'
import LauncherRow from '@/components/launcher/LauncherRow.vue'
import { useAppCards } from '@/composables/useAppCards'
import { isSetupSaas } from '@/composables/setup/useSetupWizard'
import { useRailPins } from '@/composables/useRailPins'
import { canRequestChange } from '@/utils/customerCapabilities'
import { lockedApplications } from '@/utils/lockedApplication'

// Every application the user may open, in two groups: the ones included with the platform and the specialised add-ons.
// In SaaS the applications outside the subscription are listed too, without a price: they are arranged with the sales team.
// Pinning puts an application in the sidebar; finding one by name is the command palette's job, not this page's.
const { t, te } = useI18n()
const { cards } = useAppCards({ assistant: true })
const { me } = useMe()
const saas = computed(() => me.value !== null && isSetupSaas(me.value.commercial?.mode))
const lockedApps = computed(() => (saas.value ? lockedApplications(me.value) : []))
const canRequest = computed(() => saas.value && canRequestChange(me.value))
const { pins, toggle } = useRailPins(() => cards.value.filter(card => card.pinnable).map(card => card.id))
const hydrated = useHydrated()

const descriptionOf = (id: string) => (te(`launcher.apps.${id}.description`) ? t(`launcher.apps.${id}.description`) : undefined)

const groups = computed(() => (['included', 'addon'] as const)
  .map(plan => ({ plan, cards: cards.value.filter(card => card.plan === plan) }))
  .filter(group => group.cards.length > 0))

</script>

<template>
  <SharedPageContainer data-testid="apps-page">
    <SharedPageHeader
      :title="t('launcher.title')" :description="t('launcher.subtitle')" icon="i-lucide-layout-grid"
    />

    <SharedEmptyState v-if="!cards.length && !lockedApps.length" icon="i-lucide-layout-grid" bordered :title="t('home.empty')" data-testid="apps-empty" />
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
    <HomeSection v-if="lockedApps.length" mark="diamond" :title="t('launcher.locked.title')" :subtitle="t('launcher.locked.subtitle')" data-testid="apps-locked">
      <div class="grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:grid-cols-3">
        <LauncherLockedRow v-for="app in lockedApps" :key="app.appId" :app="app" :can-request="canRequest" :action-pending="!hydrated" />
      </div>
    </HomeSection>
  </SharedPageContainer>
</template>

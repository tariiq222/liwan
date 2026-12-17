<script setup lang="ts">
import PersonalSummaryCard from '@/components/account/PersonalSummaryCard.vue'
import { usePersonalOverview } from '@/composables/usePersonalOverview'
import { usePersonalOrder } from '@/composables/usePersonalOrder'
import type { PersonalSection } from '@/modules/types'

const PRIMARY_SECTIONS = new Set<PersonalSection>(['leave', 'requests', 'schedule', 'pay'])

const { t } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const { cards, attention } = usePersonalOverview()
const customize = ref(false)
const profile = computed(() => cards.value.find(card => card.entry.section === 'profile' && card.entry.to === '/account/profile'))
const visibleCards = computed(() => (me.value && profile.value ? cards.value.filter(card => card.entry.id !== profile.value!.entry.id) : cards.value))
const { order, move, failed } = usePersonalOrder(() => visibleCards.value.map(card => card.entry.id))
const orderedCards = computed(() => order.value.flatMap(id => visibleCards.value.filter(card => card.entry.id === id)))

type OverviewCard = (typeof orderedCards.value)[number]

function isPrimaryCard(card: OverviewCard): boolean {
  if (PRIMARY_SECTIONS.has(card.entry.section)) return true
  if (card.action || card.pending || card.error) return true
  if ((card.data?.rows?.length ?? 0) > 0) return true
  const value = card.data?.value?.trim()
  return Boolean(value && value !== '0')
}

const primaryCards = computed(() => (customize.value ? orderedCards.value : orderedCards.value.filter(isPrimaryCard)))
const quietCards = computed(() => (customize.value ? [] : orderedCards.value.filter(card => !isPrimaryCard(card))))
const primaryGridClass = computed(() => (!customize.value && primaryCards.value.length === 4 ? 'grid gap-(--liwan-gap-card) sm:grid-cols-2 xl:grid-cols-4' : 'liwan-card-grid'))

function emptyServiceStatus(card: OverviewCard): string {
  switch (card.entry.id) {
    case 'hr-insurance':
      return t('account.emptyInsurance')
    case 'hr-assets':
      return t('account.emptyAssets')
    case 'hr-documents':
    case 'documents':
      return t('account.emptyDocuments')
    case 'hr-onboarding':
      return t('account.emptyOnboarding')
    case 'hr-warnings':
      return t('account.emptyWarnings')
  }
  if (card.entry.section === 'assets') return t('account.emptyAssets')
  if (card.entry.section === 'documents') return t('account.emptyDocuments')
  return t('account.emptyService')
}

function quietStatus(card: OverviewCard): string {
  if (card.data?.value?.trim() === '0') return emptyServiceStatus(card)
  return card.data?.caption?.trim() || emptyServiceStatus(card)
}

const identitySubtitle = computed(() => {
  if (!me.value) return undefined
  const data = profile.value?.data
  const value = data?.value?.trim()
  if (value && value !== me.value.name.trim()) return value
  return (value ? data?.caption?.trim() : undefined) || me.value.company.name
})
</script>

<template>
  <SharedPageContainer data-testid="personal-overview">
    <SharedPageHeader :title="t('nav.account')" :description="t('account.subtitle')" icon="i-lucide-user-round">
      <template #actions><UButton v-if="orderedCards.length > 1" :color="customize ? 'primary' : 'neutral'" :variant="customize ? 'soft' : 'ghost'" size="sm" icon="i-lucide-sliders-horizontal" :class="customize ? undefined : 'text-muted hover:text-highlighted'" :label="t(customize ? 'account.finishCustomize' : 'account.customize')" :disabled="!hydrated" :aria-pressed="customize" @click="customize = !customize" /></template>
    </SharedPageHeader>
    <SharedIdentityCard v-if="me" :id="me.id" :name="me.name" :subtitle="identitySubtitle">
      <template #actions>
        <UButton v-if="profile" :to="profile.entry.to" color="neutral" variant="outline" size="sm" icon="i-lucide-user-round" :label="t('account.viewProfile')" :disabled="!hydrated" />
        <UButton to="/account/settings" color="neutral" variant="outline" size="sm" icon="i-lucide-settings-2" :label="t('account.settings')" :disabled="!hydrated" />
      </template>
    </SharedIdentityCard>
    <SharedRecordSection v-if="attention.length" variant="panel" :title="t('account.attention')">
      <ul class="divide-y divide-default">
        <li v-for="row in attention" :key="row.id" class="py-3">
          <NuxtLink :to="row.to" class="block rounded-inner focus-visible:ring-2 focus-visible:ring-primary">
            <p class="font-medium text-highlighted">{{ row.label }}</p>
            <p v-if="row.caption" class="mt-1 text-sm text-muted">{{ row.caption }}</p>
          </NuxtLink>
        </li>
      </ul>
    </SharedRecordSection>
    <UAlert v-if="failed" color="warning" :title="t('account.preferenceError')" />
    <div v-if="primaryCards.length" :class="primaryGridClass" data-testid="personal-primary-grid">
      <PersonalSummaryCard v-for="(card, index) in primaryCards" :key="card.entry.id" :entry="card.entry" :data="card.data" :pending="card.pending" :error="card.error" :action="card.action" :customize="customize" :first="index === 0" :last="index === primaryCards.length - 1" @retry="card.retry" @move="move(card.entry.id, $event)" />
    </div>
    <SharedRecordSection v-if="quietCards.length" variant="panel" :title="t('account.otherServices')" :description="t('account.otherServicesHint')" data-testid="personal-other-services">
      <div class="grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
        <NuxtLink
          v-for="card in quietCards"
          :key="card.entry.id"
          :to="card.entry.to"
          :data-testid="`personal-quiet-${card.entry.id}`"
          class="group flex min-w-0 items-center gap-3 rounded-control border border-default p-3 transition-colors hover:bg-elevated focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary"
        >
          <span class="grid size-9 shrink-0 place-items-center rounded-tile bg-primary/10 text-primary" aria-hidden="true"><UIcon :name="card.entry.icon" class="size-4" /></span>
          <span class="min-w-0 flex-1">
            <span class="block truncate text-sm font-semibold text-highlighted">{{ t(card.entry.labelKey) }}</span>
            <span class="mt-0.5 block truncate text-xs text-muted">{{ quietStatus(card) }}</span>
          </span>
          <UIcon name="i-lucide-chevron-left" class="size-4 shrink-0 text-muted ltr:rotate-180" aria-hidden="true" />
        </NuxtLink>
      </div>
    </SharedRecordSection>
    <SharedEmptyState v-if="!orderedCards.length && !profile" icon="i-lucide-layout-grid" bordered :title="t('account.noServices')" :description="t('account.noServicesHint')" />
  </SharedPageContainer>
</template>

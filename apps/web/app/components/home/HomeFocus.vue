<script setup lang="ts">
import HomeFocusCard from '@/components/home/HomeFocusCard.vue'
import HomeFocusSkeleton from '@/components/home/HomeFocusSkeleton.vue'
import HomeSection from '@/components/home/HomeSection.vue'
import { shellModuleList } from '@/composables/nav/shellModules'
import { useMyWork } from '@/composables/useMyWork'

// «ابدأ بالأهم»: the person's work, urgent first, as a short list of rows from every application in one card, with a link
// to the whole list. Hidden with the rest of the personal surfaces when the user has no work page; an empty list says so
// instead of drawing an empty card.
const FOCUS_ROWS = 5
const { t } = useI18n()
const { available, rows, pending, settled, failed, refetch } = useMyWork()
const modules = new Map(shellModuleList().map(module => [module.id, module]))
const items = computed(() => rows.value.slice(0, FOCUS_ROWS).map(row => {
  const module = modules.get(row.module)
  return { row, label: module ? t(module.labelKey) : row.module, icon: module?.icon }
}))
</script>

<template>
  <HomeSection v-if="available" mark="triangle" :title="t('home.focus')" :subtitle="t('home.focusSubtitle')" data-testid="home-focus">
    <template #actions>
      <UButton to="/work" color="neutral" variant="link" size="sm" :label="t('home.viewAll')" data-testid="home-focus-all" />
    </template>
    <!-- Progressive: draw arrived rows as soon as one application answers, keep the skeleton if nothing has arrived
         while other providers are still pending (never flashing «لا شيء عاجل الآن» prematurely). -->
    <HomeFocusSkeleton v-if="!settled || (pending && !items.length)" />
    <SharedErrorState v-else-if="failed" data-testid="home-focus-error" @retry="refetch()" />
    <SharedEmptyState v-else-if="!items.length" bordered compact icon="i-lucide-check-circle-2" :title="t('home.focusEmpty')" data-testid="home-focus-empty" />
    <template v-else>
      <ul :aria-label="t('home.focus')" class="liwan-soft-in divide-y divide-default overflow-hidden rounded-card ring ring-default bg-default" data-testid="home-focus-list">
        <HomeFocusCard v-for="item in items" :key="item.row.id" :row="item.row" :app-label="item.label" :app-icon="item.icon" />
      </ul>
      <div v-if="pending" class="mt-2 flex items-center gap-2 text-xs text-muted" role="status" data-testid="home-focus-loading-more">
        <SharedSaduLoader decorative class="[&_svg]:size-4" />
        <span>{{ t('app.loading') }}</span>
      </div>
    </template>
  </HomeSection>
</template>

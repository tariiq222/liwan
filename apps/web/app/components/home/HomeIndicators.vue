<script setup lang="ts">
import { WORK_KINDS, workCountLabel } from '@/composables/nav/attentionModel'
import { useMyWork } from '@/composables/useMyWork'

// Three personal counts (to do, to decide, to follow) from the same rows «مهامي» lists; each card opens that tab. Hidden
// when the user cannot open «مهامي» or no application has anything to say to them. While the rows load a card shows a
// skeleton bar in the figure's place; if all providers failed it shows a dash. Neither is ever a wrong zero.
const { t } = useI18n()
const { available, grouped, pending, settled, failed, cappedKinds } = useMyWork()
const ICONS = { execute: 'i-lucide-list-checks', decide: 'i-lucide-gavel', follow: 'i-lucide-eye' } as const
// The tile wears the colour of the application most of its rows come from; no rows, or a tie between applications, keeps ink.
function dominantModule(rows: readonly { module: string }[]): string | undefined {
  const counts = new Map<string, number>()
  for (const row of rows) counts.set(row.module, (counts.get(row.module) ?? 0) + 1)
  const ranked = [...counts].sort((a, b) => b[1] - a[1])
  return ranked.length && (ranked.length === 1 || ranked[0]![1] > ranked[1]![1]) ? ranked[0]![0] : undefined
}
const stillLoading = computed(() => settled.value && pending.value)
const tiles = computed(() => WORK_KINDS.map(kind => ({
  kind,
  app: dominantModule(grouped.value[kind]),
  label: t(`home.indicator.${kind}`),
  value: !settled.value || failed.value ? null : workCountLabel(grouped.value[kind].length, cappedKinds.value.includes(kind)),
  loading: !settled.value,
  icon: ICONS[kind],
  to: `/work?tab=${kind}`,
})))
</script>

<template>
  <section v-if="available" :aria-label="t('home.indicators')" :aria-busy="pending || undefined" class="relative grid grid-cols-3 gap-(--liwan-gap-card) max-md:gap-2" data-testid="home-indicators">
    <div v-if="!settled" class="pointer-events-none absolute inset-0 z-1 flex items-center justify-center"><SharedSaduLoader /></div>
    <div v-else-if="stillLoading" class="pointer-events-none absolute end-2 top-2" data-slot="indicator-updating"><SharedSaduLoader class="[&_svg]:size-4" /></div>
    <NuxtLink
      v-for="tile in tiles"
      :key="tile.kind"
      :to="tile.to"
      :data-testid="`home-indicator-${tile.kind}`"
      :data-app="tile.app"
      class="liwan-lift flex items-center gap-(--liwan-gap-card) rounded-card ring ring-default bg-default px-5 py-5 focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary max-md:flex-col max-md:items-start max-md:gap-2 max-md:p-3"
    >
      <div>
        <div data-slot="indicator-figure" class="flex h-(--liwan-fs-display) items-center gap-2">
          <USkeleton v-if="tile.loading" aria-hidden="true" class="h-full w-12 opacity-30" data-slot="indicator-skeleton" />
          <template v-else>
            <b class="liwan-soft-in block w-fit max-w-full font-display text-(length:--liwan-fs-display) font-bold leading-none tracking-tight tabular-nums text-highlighted" dir="ltr">{{ tile.value ?? '—' }}</b>
          </template>
        </div>
        <span class="mt-1 block text-sm text-muted">{{ tile.label }}</span>
      </div>
      <span class="liwan-app-tile ms-auto size-9 max-md:order-first max-md:ms-0" aria-hidden="true"><UIcon :name="tile.icon" class="size-4.5" /></span>
    </NuxtLink>
  </section>
</template>

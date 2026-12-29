<script setup lang="ts">
import { isKpiTileActive, resolveKpiTileTo, type KpiTile } from '../../../utils/kpiTile'

// The row of metric tiles above a main or list page: compact `SharedMetricTile`s that share the row evenly (`liwan-kpi-grid`: at least 220px each, up to four across; two on a phone).
// Tiles are information, never buttons (a tile with `to` is a link). While `loading` the row is skeletons of the same size, so the
// page does not jump. The whole strip is absent when the user turned KPIs off (`useKpiVisibility`, toggled from the page header).
const props = withDefaults(defineProps<{
  tiles?: readonly KpiTile[]
  loading?: boolean
  /** Opt in to the ready compact tile geometry, with an optional caption and progress row. */
  loadingLayout?: 'figures' | 'progress'
  /** Skeleton count while loading; defaults to the number of tiles, or 4 without any. */
  skeletonCount?: number
  /** The region's accessible name; defaults to "Key figures". */
  label?: string
}>(), { tiles: () => [] })
const { t } = useI18n()
const { shown } = useKpiVisibility()
const route = useRoute()
const currentTarget = computed(() => route.fullPath ?? route.path ?? '')
const resolvedTiles = computed(() => props.tiles.map((tile) => {
  const active = isKpiTileActive(tile, currentTarget.value)
  return { ...tile, active, to: resolveKpiTileTo(tile, active, props.tiles) }
}))
const skeletons = computed(() => props.skeletonCount ?? (props.tiles.length || 4))
</script>

<template>
  <section v-if="shown" data-slot="kpi-strip" class="liwan-kpi-grid relative" :aria-busy="props.loading || undefined" :aria-label="props.label ?? t('states.metrics')">
    <div v-if="props.loading" role="status" :aria-label="t('app.loading')" class="pointer-events-none absolute inset-0 z-1 flex items-center justify-center"><SharedSaduLoader decorative /></div>
    <template v-if="!props.loading">
      <SharedMetricTile
        v-for="tile in resolvedTiles"
        :key="tile.id"
        density="compact"
        :tone="tile.tone"
        :icon="tile.icon"
        :label="tile.label"
        :value="tile.value"
        :hint="tile.hint"
        :hint-tone="tile.hintTone"
        :progress="tile.progress"
        :to="tile.to"
        :active="tile.active"
        value-dir="ltr"
      />
    </template>
    <template v-else-if="props.loadingLayout">
      <SharedMetricTile v-for="n in skeletons" :key="n" density="compact" loading class="opacity-30" :loading-progress="props.loadingLayout === 'progress'" label="" :value="null" />
    </template>
    <template v-else>
      <USkeleton v-for="n in skeletons" :key="n" class="h-[4.5rem] rounded-card opacity-30" aria-hidden="true" />
    </template>
  </section>
</template>

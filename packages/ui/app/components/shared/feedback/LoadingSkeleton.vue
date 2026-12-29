<script setup lang="ts">
import SaduLoader from './SaduLoader.vue'
// One mark per loading surface. Quiet placeholders retain the ready layout without extra announcements.
const props = withDefaults(defineProps<{ variant?: 'rows' | 'record' | 'cards'; count?: number }>(), { variant: 'rows', count: 3 })
const { t } = useI18n()
</script>

<template>
  <div role="status" :aria-label="t('app.loading')" data-slot="loading-skeleton" :data-variant="props.variant" aria-busy="true" class="relative py-8">
    <div class="pointer-events-none absolute inset-0 z-1 flex items-center justify-center"><SaduLoader decorative /></div>
    <div aria-hidden="true" class="opacity-30">
      <div v-if="props.variant === 'rows'" class="space-y-3">
        <USkeleton v-for="n in props.count" :key="n" class="h-12" />
      </div>
      <div v-else-if="props.variant === 'record'" class="grid gap-6 lg:grid-cols-3">
        <div class="space-y-3 lg:col-span-2">
          <USkeleton class="h-7 w-1/2" />
          <USkeleton class="h-4 w-3/4" />
          <USkeleton v-for="n in props.count" :key="n" class="h-24" />
        </div>
        <div class="space-y-3">
          <USkeleton v-for="n in 4" :key="n" class="h-6" />
        </div>
      </div>
      <div v-else class="grid gap-3 sm:grid-cols-2 xl:grid-cols-4">
        <USkeleton v-for="n in props.count" :key="n" class="h-24" />
      </div>
    </div>
  </div>
</template>

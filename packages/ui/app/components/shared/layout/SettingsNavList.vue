<script setup lang="ts">
/*
 * Calm grouped card for settings navigation rows (SharedSettingsNavRow): optional section header with the
 * Sadu diamond mark, muted description and end-side `#actions`, above a bordered card whose direct children
 * are separated by hairline dividers.
 */
const props = defineProps<{
  id?: string
  title?: string
  description?: string
  testId?: string
}>()

const slots = useSlots()
defineSlots<{
  default?: () => unknown
  actions?: () => unknown
}>()

const fallbackId = useId()
const headingId = computed(() => (props.id ? `${props.id}-heading` : `${fallbackId}-heading`))
</script>

<template>
  <section
    :id="props.id"
    class="liwan-settings-nav-list grid gap-3"
    :class="{ 'liwan-settings-anchor': Boolean(props.id) }"
    :aria-labelledby="props.title ? headingId : undefined"
    :data-testid="props.testId"
    data-slot="settings-nav-list"
  >
    <header v-if="props.title || props.description || slots.actions" class="flex flex-wrap items-end justify-between gap-3">
      <div v-if="props.title || props.description" class="grid min-w-0 gap-0.5">
        <h2 v-if="props.title" :id="headingId" class="flex items-center gap-2 text-sm font-semibold text-highlighted">
          <span class="liwan-sadu-diamond-mark" aria-hidden="true" />
          <span>{{ props.title }}</span>
        </h2>
        <p v-if="props.description" class="text-xs text-muted">{{ props.description }}</p>
      </div>
      <div v-if="slots.actions" class="shrink-0">
        <slot name="actions" />
      </div>
    </header>
    <div class="liwan-settings-nav-card" data-slot="settings-nav-card">
      <slot />
    </div>
  </section>
</template>

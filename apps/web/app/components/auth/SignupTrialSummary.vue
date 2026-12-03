<script setup lang="ts">
// The "what the trial includes" card on the ink half of the signup page: the trial price and period, then one icon row per
// included quantity (users, storage, extra branches, apps). It only lays out what the signup offer already says.
defineProps<{
  title: string
  price: string
  period: string
  items: readonly { icon: string; label: string }[]
}>()
</script>

<template>
  <section class="grid max-w-md gap-4 rounded-card bg-white/6 p-6 ring ring-white/12" data-testid="signup-trial-summary">
    <div class="grid gap-1">
      <h3 class="text-sm font-medium text-white/70">{{ title }}</h3>
      <p class="font-display text-3xl font-bold"><bdi dir="ltr">{{ price }}</bdi> <small class="text-sm font-normal text-white/70">{{ period }}</small></p>
    </div>
    <ul class="grid grid-cols-2 gap-3">
      <li v-for="item in items" :key="item.icon" class="flex items-center gap-3 text-sm">
        <span class="grid size-9 shrink-0 place-items-center rounded-control bg-white/10"><UIcon :name="item.icon" class="size-5" aria-hidden="true" /></span>
        <span>{{ item.label }}</span>
      </li>
    </ul>
  </section>
</template>

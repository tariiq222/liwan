<script setup lang="ts">
// Summary card on the ink brand half of signup (and founder invite): optional workspace identity block,
// two-column pricing (today = 0 + estimated price after trial using SAMA Saudi Riyal symbol), included items,
// and an optional list of selected app names.
withDefaults(defineProps<{
  title?: string
  todayLabel?: string
  todayMinor?: number
  period?: string
  currency?: string
  exponent?: number
  estimatedTitle?: string
  estimatedMinor?: number
  estimatedPeriod?: string
  vatNote?: string
  workspaceHost?: string
  companyName?: string
  email?: string
  selectedAppsLabel?: string
  selectedAppNames?: readonly string[]
  items?: readonly { icon: string; label: string }[]
}>(), {
  todayMinor: 0,
  currency: 'SAR',
  exponent: 2,
  items: () => [],
})
</script>

<template>
  <section class="grid max-w-md gap-4 rounded-card bg-white/6 p-6 text-start ring ring-white/12" data-testid="signup-trial-summary">
    <div v-if="workspaceHost || companyName || email" class="grid gap-1 border-b border-white/12 pb-3 text-start" data-testid="signup-summary-workspace">
      <p v-if="companyName" class="text-sm font-semibold text-white">{{ companyName }}</p>
      <p v-if="workspaceHost" class="text-sm font-medium text-white/90">
        <bdi dir="ltr">{{ workspaceHost }}</bdi>
      </p>
      <p v-if="email" class="text-xs text-white/70">
        <bdi dir="ltr">{{ email }}</bdi>
      </p>
    </div>

    <div v-if="todayLabel || estimatedTitle" class="grid gap-4" :class="estimatedTitle !== undefined && estimatedMinor !== undefined ? 'grid-cols-2' : ''">
      <div v-if="todayLabel" class="grid content-start gap-1">
        <p class="text-xs font-medium text-white/70">{{ todayLabel }}</p>
        <p class="font-display text-2xl font-bold text-white" data-testid="signup-summary-today">
          <AuthSignupMoney :minor="todayMinor" :currency="currency" :exponent="exponent" />
        </p>
        <p v-if="period" class="text-xs text-white/70">{{ period }}</p>
      </div>
      <div
        v-if="estimatedTitle !== undefined && estimatedMinor !== undefined"
        class="grid content-start gap-1 border-s border-white/12 ps-4"
        data-testid="signup-summary-estimated"
      >
        <p class="text-xs font-medium text-white/70">{{ estimatedTitle }}</p>
        <p class="font-display text-2xl font-bold text-white">
          <AuthSignupMoney :minor="estimatedMinor" :currency="currency" :exponent="exponent" />
        </p>
        <p v-if="estimatedPeriod" class="text-xs text-white/70">{{ estimatedPeriod }}</p>
        <p v-if="vatNote" class="text-xs text-white/60">{{ vatNote }}</p>
      </div>
    </div>

    <div v-if="items.length" class="grid gap-3 border-t border-white/12 pt-4">
      <h3 v-if="title" class="text-xs font-medium text-white/70">{{ title }}</h3>
      <ul class="grid grid-cols-2 gap-3">
        <li v-for="item in items" :key="item.icon" class="flex items-center gap-2.5 text-sm">
          <span class="grid size-8 shrink-0 place-items-center rounded-control bg-white/10">
            <UIcon :name="item.icon" class="size-4" aria-hidden="true" />
          </span>
          <span>{{ item.label }}</span>
        </li>
      </ul>
    </div>

    <div v-if="selectedAppNames?.length" class="grid gap-1 border-t border-white/12 pt-3 text-xs text-white/80" data-testid="signup-summary-apps">
      <span v-if="selectedAppsLabel" class="font-medium text-white/70">{{ selectedAppsLabel }}</span>
      <span>{{ selectedAppNames.join(' · ') }}</span>
    </div>
  </section>
</template>

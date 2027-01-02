<script setup lang="ts">
import type { ShellRailItem } from '@liwan/ui/app/types/shell'
import { resolveRailPins, toggleRailPin } from '@/composables/nav/railPins'

const props = defineProps<{
  applications: ShellRailItem[]
  initialPins: string[]
  timeRemaining?: string
  endingSoon?: boolean
  readOnly?: boolean
  canRequestQuote?: boolean
}>()
const emit = defineEmits<{ save: [ids: string[]]; skip: []; close: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const selected = ref([...props.initialPins])
const selectedIds = computed(() => resolveRailPins(props.applications.map(item => item.id), selected.value))

function toggle(id: string) {
  if (!hydrated.value) return
  selected.value = toggleRailPin(selectedIds.value, id)
}

function save() {
  if (hydrated.value) emit('save', selectedIds.value)
}
</script>

<template>
  <div class="flex flex-col gap-(--liwan-gap-section) p-6 sm:p-8" data-testid="setup-demo-apps-view">
    <div class="flex items-start justify-between gap-4">
      <SharedBrandWordmark size="md" />
      <UButton color="neutral" variant="ghost" square icon="i-lucide-x" :aria-label="t('app.close')" :disabled="!hydrated" class="pointer-coarse:min-h-11 pointer-coarse:min-w-11" data-testid="setup-demo-close" @click="emit('close')" />
    </div>
    <SharedSaduDivider />
    <div class="flex flex-col gap-(--liwan-gap-card) sm:flex-row sm:items-end sm:justify-between">
      <div class="min-w-0 space-y-2">
        <h2 class="font-display text-(length:--liwan-fs-greeting) leading-tight font-bold text-highlighted">{{ t('setup.demoApps.welcome') }}</h2>
        <p class="text-sm leading-relaxed text-muted">{{ t('setup.demoApps.description') }}</p>
      </div>
      <SharedSubCard v-if="timeRemaining" class="flex shrink-0 items-center gap-4 bg-(--primary-solid) text-(--primary-solid-foreground)" data-testid="setup-demo-countdown">
        <UIcon name="i-lucide-timer" class="size-6" aria-hidden="true" />
        <div class="space-y-1">
          <p class="text-xs opacity-80">{{ t('setup.demoApps.timeRemaining') }}</p>
          <p dir="ltr" class="font-display text-(length:--liwan-fs-greeting) leading-tight font-bold tabular-nums">{{ timeRemaining }}</p>
        </div>
      </SharedSubCard>
    </div>
    <UAlert v-if="endingSoon" color="warning" variant="subtle" icon="i-lucide-timer" role="status" :title="t('demo.notice.endingSoon')" />
    <UAlert v-if="readOnly" color="info" variant="subtle" icon="i-lucide-eye" role="status" :title="t('demo.notice.activeReadOnly')" />
    <UAlert
      color="warning"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      role="alert"
      :title="t('setup.welcome.demoTitle')"
      :description="t('setup.welcome.demoDescription')"
      data-testid="setup-demo-notice"
    />
    <SharedSubCard v-if="canRequestQuote" tone="tinted" class="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
      <p class="text-sm text-toned">{{ t('setup.demoApps.quoteHint') }}</p>
      <UButton to="/demo/quote" color="primary" variant="solid" size="lg" class="w-full justify-center sm:w-auto" icon="i-lucide-handshake" :label="t('demo.quote.title')" :disabled="!hydrated" data-testid="setup-demo-quote" @click="emit('close')" />
    </SharedSubCard>
    <form class="flex flex-col gap-(--liwan-gap-section)" @submit.prevent="save">
      <fieldset class="min-w-0">
        <legend class="mb-3 text-sm font-semibold text-highlighted">{{ t('setup.demoApps.title') }}</legend>
        <div class="grid grid-cols-2 gap-(--liwan-gap-card) sm:grid-cols-3" data-testid="setup-demo-choices">
          <label v-for="item in applications" :key="item.id" class="flex min-h-11 min-w-0 cursor-pointer items-center gap-2 rounded-control bg-elevated/40 p-(--liwan-subcard-pad) ring ring-default has-[:checked]:bg-primary/5 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-primary">
            <UCheckbox :model-value="selectedIds.includes(item.id)" :aria-label="t(item.labelKey)" :disabled="!hydrated" :data-testid="`setup-demo-app-${item.id}`" @update:model-value="toggle(item.id)" />
            <ShellAppTile :app="item.id" :icon="item.icon" size="sm" />
            <span class="min-w-0 break-words text-xs font-semibold sm:text-sm text-highlighted">{{ t(item.labelKey) }}</span>
          </label>
        </div>
      </fieldset>
      <p class="text-xs leading-relaxed text-muted">{{ t('setup.demoApps.editHint') }}</p>
      <div class="flex flex-wrap items-center justify-between gap-3 border-t border-default pt-4">
        <UButton to="/apps" color="neutral" variant="link" :label="t('setup.demoApps.allApps')" class="pointer-coarse:min-h-11" data-testid="setup-demo-all-apps" @click="emit('close')" />
        <div class="flex flex-wrap items-center gap-2">
          <UButton type="button" color="neutral" variant="outline" :label="t('setup.demoApps.skip')" :disabled="!hydrated" class="pointer-coarse:min-h-11" data-testid="setup-demo-skip" @click="emit('skip')" />
          <UButton type="submit" color="neutral" variant="outline" :label="t('setup.demoApps.start')" :disabled="!hydrated" class="pointer-coarse:min-h-11" data-testid="setup-demo-start" />
        </div>
      </div>
    </form>
  </div>
</template>

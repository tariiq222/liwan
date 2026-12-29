<script setup lang="ts">
import type { ShellRailItem } from '@liwan/ui/app/types/shell'
import { resolveRailPins, toggleRailPin } from '@/composables/nav/railPins'

const props = defineProps<{
  applications: ShellRailItem[]
  initialPins: string[]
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
    <div class="space-y-2">
      <h2 class="font-display text-2xl font-bold text-highlighted">{{ t('setup.demoApps.title') }}</h2>
      <p class="text-sm leading-relaxed text-muted">{{ t('setup.demoApps.description') }}</p>
    </div>
    <UAlert
      color="warning"
      variant="subtle"
      icon="i-lucide-triangle-alert"
      role="alert"
      :title="t('setup.welcome.demoTitle')"
      :description="t('setup.welcome.demoDescription')"
      data-testid="setup-demo-notice"
    />
    <form class="flex flex-col gap-(--liwan-gap-section)" @submit.prevent="save">
      <fieldset class="min-w-0">
        <legend class="sr-only">{{ t('setup.demoApps.title') }}</legend>
        <div class="liwan-card-grid" data-testid="setup-demo-choices">
          <label v-for="item in applications" :key="item.id" class="flex min-h-11 min-w-0 cursor-pointer items-center gap-3 rounded-control border border-default p-3 has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-primary">
            <UCheckbox :model-value="selectedIds.includes(item.id)" :aria-label="t(item.labelKey)" :disabled="!hydrated" :data-testid="`setup-demo-app-${item.id}`" @update:model-value="toggle(item.id)" />
            <ShellAppTile :app="item.id" :icon="item.icon" size="md" />
            <span class="min-w-0 break-words text-sm font-semibold text-highlighted">{{ t(item.labelKey) }}</span>
          </label>
        </div>
      </fieldset>
      <p class="text-xs leading-relaxed text-muted">{{ t('setup.demoApps.editHint') }}</p>
      <div class="flex flex-wrap items-center justify-between gap-3 border-t border-default pt-4">
        <UButton to="/apps" color="neutral" variant="link" :label="t('setup.demoApps.allApps')" class="pointer-coarse:min-h-11" data-testid="setup-demo-all-apps" @click="emit('close')" />
        <div class="flex flex-wrap items-center gap-2">
          <UButton type="button" color="neutral" variant="outline" :label="t('setup.demoApps.skip')" :disabled="!hydrated" class="pointer-coarse:min-h-11" data-testid="setup-demo-skip" @click="emit('skip')" />
          <UButton type="submit" color="primary" :label="t('setup.demoApps.start')" :disabled="!hydrated" class="pointer-coarse:min-h-11" data-testid="setup-demo-start" />
        </div>
      </div>
    </form>
  </div>
</template>

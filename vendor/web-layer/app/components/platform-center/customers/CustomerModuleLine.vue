<script setup lang="ts">
import type { PlatformFeature } from '@liwan/contracts'
import { moduleChoice, moduleChange, moduleClosure, moduleRegistry, moduleRows, type ModuleDefinition } from './moduleChoices'

const props = defineProps<{
  line: { id: number; product_code: string | null; product_name: string; options?: unknown }
  application: { name_ar: string; name_en: string; modules: ModuleDefinition[] } | null
  delivered: Record<string, unknown> | null
  registry: PlatformFeature[]
  selection?: string[]
  editing: boolean
  disabled: boolean
}>()
const emit = defineEmits<{ change: [keys: string[]] }>()
const { t, locale } = useI18n()
const modules = computed(() => props.application?.modules ?? [])
const choice = computed(() => props.selection === undefined ? moduleChoice(props.line) : moduleChoice({ options: props.selection }))
const rows = computed(() => moduleRows(props.selection === undefined ? props.line : { options: props.selection }, modules.value, props.delivered))
const source = computed(() => moduleRegistry(modules.value, props.registry))
const keys = computed(() => choice.value.mode === 'whole' ? modules.value.map(module => module.key) : choice.value.keys)
const unsupported = computed(() => choice.value.mode === 'unsupported' || moduleClosure(keys.value, modules.value) === null)
const title = computed(() => props.application ? (locale.value === 'ar' ? props.application.name_ar : props.application.name_en) : props.line.product_name)
function label(key: string) { return source.value.labels[key]?.[locale.value === 'ar' ? 'ar' : 'en'] ?? t('platformCenterModules.unknownModule', { key }) }
function toggle(key: string, checked: boolean | 'indeterminate') {
  if (!props.editing || props.disabled || unsupported.value) return
  const next = moduleChange(keys.value, key, checked === true, modules.value)
  if (next) emit('change', next)
}
function preset(features: string[]) {
  if (!props.editing || props.disabled || unsupported.value) return
  const next = moduleClosure(features, modules.value)
  if (next) emit('change', next)
}
</script>

<template>
  <SharedSubCard class="space-y-3" :data-testid="`customer-module-line-${line.id}`">
    <div class="flex flex-wrap items-center justify-between gap-2">
      <h3 class="text-sm font-semibold text-highlighted">{{ title }}</h3>
      <SharedStatusBadge :tone="choice.mode === 'whole' ? 'warning' : 'neutral'" :label="t(`platformCenterModules.choice.${choice.mode === 'whole' ? 'whole' : choice.mode === 'unsupported' ? 'unsupported' : choice.keys.length ? 'selected' : 'base'}`)" />
    </div>
    <p v-if="choice.mode === 'whole'" class="text-xs text-muted">{{ t('platformCenterModules.wholeHint') }}</p>
    <p v-if="!application" class="text-sm text-muted">{{ t('platformCenterModules.unmapped') }}</p>
    <template v-else>
      <p v-if="unsupported" role="status" class="text-sm text-warning">{{ t('platformCenterModules.unsupportedChoice') }}</p>
      <div v-if="editing && !unsupported && modules.length" class="flex flex-wrap gap-2">
        <UButton type="button" color="neutral" variant="outline" size="sm" :disabled="disabled" :label="t('platformCenterModules.baseOnly')" @click="emit('change', [])" />
        <UButton type="button" color="neutral" variant="outline" size="sm" :disabled="disabled" :label="t('platformCenterModules.selectAll')" @click="preset(modules.map(module => module.key))" />
        <UButton v-for="item in source.presets" :key="item.id" type="button" color="neutral" variant="soft" size="sm" :disabled="disabled" :label="locale === 'ar' ? item.label_ar : item.label_en" @click="preset(item.features)" />
      </div>
      <ul v-if="rows.length" class="divide-y divide-default">
        <li v-for="row in rows" :key="row.key" class="flex flex-wrap items-start justify-between gap-3 py-3">
          <div class="min-w-0 flex-1 space-y-1">
            <UCheckbox :model-value="row.chosen === true" :label="label(row.key)" :disabled="!editing || disabled || unsupported" @update:model-value="value => toggle(row.key, value)" />
            <p v-if="row.requires.length" class="text-xs text-muted">{{ t('platformCenterModules.requires') }}<span v-for="dependency in row.requires" :key="dependency" class="ms-2">{{ label(dependency) }}</span></p>
          </div>
          <SharedStatusBadge :tone="row.delivered === null ? 'neutral' : row.delivered ? 'success' : 'warning'" :label="t(`platformCenterModules.delivered.${row.delivered === null ? 'unknown' : row.delivered ? 'on' : 'off'}`)" />
        </li>
      </ul>
      <p v-else class="text-sm text-muted">{{ t('platformCenterModules.noModules') }}</p>
    </template>
  </SharedSubCard>
</template>

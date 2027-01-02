<script setup lang="ts">
import { SUBSCRIPTION_LIMITS } from '@liwan/contracts'
import { parseLimitInput, type LimitRow } from './moduleLimits'

const props = defineProps<{ lineId: number; rows: LimitRow[]; edits?: ReadonlyMap<string, string>; ambiguous: boolean; editing: boolean; disabled: boolean }>()
const emit = defineEmits<{ change: [key: string, text: string] }>()
const { t, locale } = useI18n()
const titleId = useId()
const count = (value: number) => value.toLocaleString('en-US')
const label = (row: LimitRow) => row.label?.[locale.value === 'ar' ? 'ar' : 'en'] ?? t('platformCenterModules.limits.unknown', { key: row.key })
const current = (row: LimitRow) => row.current === undefined ? undefined : t('platformCenterModules.limits.current', { value: row.current === null ? t('platformCenterModules.limits.unlimited') : count(row.current) })
const text = (row: LimitRow) => props.edits?.get(row.key) ?? (row.stored === null ? '' : String(row.stored))
const error = (row: LimitRow) => parseLimitInput(text(row)).ok ? undefined : t('platformCenterModules.limits.invalid', { max: count(SUBSCRIPTION_LIMITS.limitValue) })
</script>

<template>
  <div role="group" :aria-labelledby="titleId" class="space-y-3 border-t border-default pt-3">
    <h4 :id="titleId" class="text-sm font-medium text-highlighted">{{ t('platformCenterModules.limits.title') }}</h4>
    <p v-if="ambiguous" class="text-xs text-muted">{{ t('platformCenterModules.limits.ambiguous') }}</p>
    <div v-if="editing && !ambiguous" class="liwan-auto-grid">
      <UFormField v-for="row in rows" :key="row.key" :name="`limit-${lineId}-${row.key}`" :label="label(row)" :help="current(row)" :error="error(row)">
        <UInput :model-value="text(row)" class="w-full" inputmode="numeric" dir="ltr" autocomplete="off" :placeholder="t('platformCenterModules.limits.default')" :disabled="disabled" @update:model-value="value => emit('change', row.key, String(value ?? ''))" />
      </UFormField>
    </div>
    <dl v-else class="liwan-auto-grid">
      <div v-for="row in rows" :key="row.key" class="min-w-0">
        <dt class="text-xs text-muted">{{ label(row) }}</dt>
        <dd class="mt-1 text-sm font-medium text-highlighted"><bdi>{{ row.stored === null ? t('platformCenterModules.limits.default') : count(row.stored) }}</bdi></dd>
        <dd v-if="current(row)" class="text-xs text-muted">{{ current(row) }}</dd>
      </div>
    </dl>
  </div>
</template>

<script setup lang="ts">
import type { PlatformFeature } from '@liwan/contracts'
import { moduleChoice, moduleChange, moduleClosure, moduleRegistry, moduleRows, type ModuleDefinition } from './moduleChoices'
import { limitRows, type LimitMap } from './moduleLimits'
import { modulePrice, type PricingPlan } from './modulePricing'
import CustomerModuleLimits from './CustomerModuleLimits.vue'
import { formatCurrency } from '@/utils/formatCurrency'

const props = defineProps<{
  line: { id: number; product_id: number; product_code: string | null; product_name: string; unit_price: number; options?: unknown; limits?: LimitMap }
  application: { name_ar: string; name_en: string; modules: ModuleDefinition[]; limits: string[] } | null
  delivered: Record<string, unknown> | null
  registry: PlatformFeature[]
  selection?: string[]
  limitEdits?: ReadonlyMap<string, string>
  limitsAmbiguous: boolean
  pricing?: PricingPlan
  prices: ReadonlyMap<number, string>
  currency: string
  editing: boolean
  disabled: boolean
}>()
const emit = defineEmits<{ change: [keys: string[]]; price: [productId: number, value: string]; limit: [key: string, text: string] }>()
const { t, locale } = useI18n()
const modules = computed(() => props.application?.modules ?? [])
const choice = computed(() => props.selection === undefined ? moduleChoice(props.line) : moduleChoice({ options: props.selection }))
const rows = computed(() => moduleRows(props.selection === undefined ? props.line : { options: props.selection }, modules.value, props.delivered))
const limits = computed(() => props.application ? limitRows(props.application, props.line, props.delivered, props.registry) : [])
const source = computed(() => moduleRegistry(modules.value, props.registry))
const keys = computed(() => choice.value.mode === 'whole' ? modules.value.map(module => module.key) : choice.value.keys)
const unsupported = computed(() => choice.value.mode === 'unsupported' || moduleClosure(keys.value, modules.value) === null)
const title = computed(() => props.application ? (locale.value === 'ar' ? props.application.name_ar : props.application.name_en) : props.line.product_name)
const priceValue = (id: number, fallback: string) => props.prices.get(id) ?? fallback
const priceError = (id: number, fallback: string) => modulePrice(priceValue(id, fallback), props.currency) === null ? t('platformCenterModules.invalidPrice') : undefined
const money = (amount: number) => formatCurrency(amount, props.currency, locale.value)
function modulePriceFor(key: string) { return props.pricing?.modules.find(module => module.key === key) }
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
    <div v-if="pricing && !pricing.error" class="space-y-1">
      <UFormField v-if="editing" :name="`base-price-${line.id}`" :label="t('platformCenterModules.basePrice', { currency })" :error="priceError(line.product_id, String(line.unit_price))">
        <UInput :model-value="priceValue(line.product_id, String(line.unit_price))" inputmode="decimal" dir="ltr" :disabled="disabled" @update:model-value="value => emit('price', line.product_id, String(value ?? ''))" />
      </UFormField>
      <p v-else class="text-sm text-muted">{{ t('platformCenterModules.basePrice', { currency }) }}: <bdi>{{ money(line.unit_price) }}</bdi></p>
    </div>
    <template v-if="application">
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
            <template v-if="pricing && !pricing.error && modulePriceFor(row.key)">
              <UFormField v-if="editing && row.chosen" :name="`module-price-${line.id}-${row.key}`" :label="t('platformCenterModules.optionPrice', { name: label(row.key), currency })" :error="priceError(modulePriceFor(row.key)!.product.id, modulePriceFor(row.key)!.price)">
                <UInput :model-value="priceValue(modulePriceFor(row.key)!.product.id, modulePriceFor(row.key)!.price)" inputmode="decimal" dir="ltr" :disabled="disabled || unsupported" @update:model-value="value => emit('price', modulePriceFor(row.key)!.product.id, String(value ?? ''))" />
              </UFormField>
              <p v-else-if="row.chosen" class="text-sm text-muted">{{ t('platformCenterModules.optionPrice', { name: label(row.key), currency }) }}: <bdi>{{ money(Number(modulePriceFor(row.key)!.price)) }}</bdi></p>
            </template>
          </div>
          <SharedStatusBadge :tone="row.delivered === null ? 'neutral' : row.delivered ? 'success' : 'warning'" :label="t(`platformCenterModules.delivered.${row.delivered === null ? 'unknown' : row.delivered ? 'on' : 'off'}`)" />
        </li>
      </ul>
      <p v-else class="text-sm text-muted">{{ t('platformCenterModules.noModules') }}</p>
      <CustomerModuleLimits v-if="limits.length" :line-id="line.id" :rows="limits" :edits="limitEdits" :ambiguous="limitsAmbiguous" :editing="editing" :disabled="disabled" @change="(key, text) => emit('limit', key, text)" />
    </template>
  </SharedSubCard>
</template>

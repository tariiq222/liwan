<script setup lang="ts">
import type { ProjectEvm } from '@liwan/contracts'
import { formatEvmMoney, formatIndex, indexBadgeTone, indexBandKey, indexTone } from './evm'

// CPI and SPI as headline tiles (colour bands), then the amounts and the forecasts. A null figure reads "not enough data".
const props = defineProps<{ evm: ProjectEvm }>()
const { t, locale } = useI18n()
const unknown = computed(() => t('projects.evm.notEnough'))
const money = (value: number | null) => value === null || !props.evm.currency ? unknown.value : formatEvmMoney(value, props.evm.currency, locale.value)
const rows = computed(() => [
  ['bac', props.evm.bac], ['pv', props.evm.pv], ['ev', props.evm.ev], ['ac', props.evm.ac], ['sv', props.evm.sv], ['cv', props.evm.cv],
  ['eac', props.evm.eac], ['etc', props.evm.etc], ['vac', props.evm.vac], ['tcpi', props.evm.tcpi],
] as const)
const isIndex = (key: string) => key === 'tcpi'
</script>

<template>
  <div class="space-y-(--liwan-gap-card)">
    <div class="grid grid-cols-1 gap-(--liwan-gap-card) sm:grid-cols-2">
      <SharedMetricTile
        v-for="[key, icon, value] in ([['spi', 'i-lucide-calendar-clock', evm.spi], ['cpi', 'i-lucide-wallet', evm.cpi]] as const)"
        :key="key"
        density="compact"
        :icon="icon"
        :tone="indexTone(value)"
        :label="t(`projects.evm.indices.${key}`)"
        :value="formatIndex(value, unknown, locale)"
        value-dir="ltr"
        :hint="t(`projects.evm.indices.${key}Hint`)"
        :data-testid="`evm-${key}`"
        :data-band="indexTone(value)"
      >
        <SharedStatusBadge v-if="value !== null" class="mt-1 w-fit" size="sm" :tone="indexBadgeTone(value)" :label="t(indexBandKey(key, value)!)" />
      </SharedMetricTile>
    </div>
    <SharedRecordSection variant="panel" data-testid="evm-figures">
      <dl class="grid grid-cols-1 gap-x-8 divide-y divide-default lg:grid-cols-2 lg:divide-y-0">
        <div
          v-for="[key, value] in rows"
          :key="key"
          class="flex items-baseline justify-between gap-4 py-2.5 text-sm lg:border-b lg:border-default lg:[&:nth-last-child(-n+2)]:border-b-0"
        >
          <dt class="min-w-0 text-muted">{{ t(`projects.evm.figures.${key}`) }}</dt>
          <dd class="shrink-0 font-medium text-highlighted">
            <span dir="ltr" class="tabular-nums" :data-testid="`evm-${key}`">{{ isIndex(key) ? formatIndex(value, unknown, locale) : money(value) }}</span>
          </dd>
        </div>
      </dl>
    </SharedRecordSection>
  </div>
</template>

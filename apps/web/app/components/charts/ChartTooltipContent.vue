<script setup lang="ts">
import type { HTMLAttributes } from "vue"
import type { ChartConfig } from "."
import { computed } from "vue"

const props = withDefaults(defineProps<{
  hideLabel?: boolean
  hideIndicator?: boolean
  indicator?: "line" | "dot" | "dashed"
  nameKey?: string
  labelKey?: string
  labelFormatter?: (d: number | Date) => string
  payload?: Record<string, any>
  config?: ChartConfig
  class?: HTMLAttributes["class"]
  color?: string
  x?: number | Date
  locale?: string
}>(), {
  payload: () => ({}),
  config: () => ({}),
  indicator: "dot",
})

const numberFormatter = computed(() => new Intl.NumberFormat(props.locale || (typeof document !== "undefined" ? document.documentElement.lang || undefined : undefined)))

const payload = computed(() => {
  return Object.entries(props.payload).map(([key, value]) => {
    // const key = `${props.nameKey || item.name || item.dataKey || "value"}`
    const itemConfig = props.config[key]
    const indicatorColor = props.config[key]?.color ?? props.payload.fill

    return { key, value, itemConfig, indicatorColor }
  }).filter(i => i.itemConfig)
})

const nestLabel = computed(() => Object.keys(props.payload).length === 1 && props.indicator !== "dot")
const tooltipLabel = computed(() => {
  if (props.hideLabel)
    return null
  if (props.labelFormatter && props.x !== undefined) {
    return props.labelFormatter(props.x)
  }
  return props.labelKey ? props.config[props.labelKey]?.label || props.payload[props.labelKey] : props.x
})
</script>

<template>
  <div
    :class="['ring ring-default bg-default grid min-w-[8rem] items-start gap-1.5 rounded-control px-3 py-2 text-xs shadow-md', props.class]"
  >
    <slot>
      <div v-if="!nestLabel && tooltipLabel" class="font-medium">
        {{ tooltipLabel }}
      </div>
      <div class="grid gap-1.5">
        <div
          v-for="{ value, itemConfig, indicatorColor, key } in payload"
          :key="key"
          :class="['[&>svg]:text-muted flex w-full flex-wrap items-stretch gap-2 [&>svg]:h-2.5 [&>svg]:w-2.5', indicator === 'dot' && 'items-center']"
        >
          <div
            v-if="!hideIndicator"
            :class="[
              'shrink-0 rounded-full border-(--color-border) bg-(--color-bg)',
              {
                'h-2.5 w-2.5': indicator === 'dot',
                'w-1': indicator === 'line',
                'w-0 border-[1.5px] border-dashed bg-transparent': indicator === 'dashed',
                'my-0.5': nestLabel && indicator === 'dashed',
              },
            ]"
            :style="{
              '--color-bg': indicatorColor,
              '--color-border': indicatorColor,
            }"
          />

          <div :class="['flex flex-1 justify-between leading-none', nestLabel ? 'items-end' : 'items-center']">
            <div class="grid gap-1.5">
              <div v-if="nestLabel" class="font-medium">
                {{ tooltipLabel }}
              </div>
              <span class="text-muted">
                {{ itemConfig?.label || value }}
              </span>
            </div>
            <span v-if="value !== undefined && value !== null" class="text-highlighted font-medium tabular-nums">
              <bdi dir="ltr">{{ typeof value === 'number' ? numberFormatter.format(value) : value }}</bdi>
            </span>
          </div>
        </div>
      </div>
    </slot>
  </div>
</template>

<script setup lang="ts">
// SAMA-compliant Saudi Riyal amount presentation (symbol to the left of Western 0-9 digits in dir="ltr"),
// with standard Intl currency formatting fallback for non-SAR currencies.
const props = withDefaults(defineProps<{
  minor: number
  currency?: string
  exponent?: number
}>(), {
  currency: 'SAR',
  exponent: 2,
})

const { locale } = useI18n()
const numberLocale = computed(() => (locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value))
const isSar = computed(() => props.currency === 'SAR')
const majorAmount = computed(() => props.minor / 10 ** props.exponent)

const formattedNumber = computed(() => new Intl.NumberFormat(numberLocale.value, {
  minimumFractionDigits: props.exponent,
  maximumFractionDigits: props.exponent,
}).format(majorAmount.value))

const formattedFallback = computed(() => new Intl.NumberFormat(numberLocale.value, {
  style: 'currency',
  currency: props.currency,
  minimumFractionDigits: props.exponent,
  maximumFractionDigits: props.exponent,
}).format(majorAmount.value))
</script>

<template>
  <bdi v-if="isSar" dir="ltr" class="inline-flex items-baseline gap-1 tabular-nums">
    <UIcon name="i-liwan-riyal" class="size-[0.9em] shrink-0 self-center" aria-hidden="true" />
    <span>{{ formattedNumber }}</span>
    <span class="sr-only">SAR</span>
  </bdi>
  <bdi v-else dir="ltr" class="tabular-nums">{{ formattedFallback }}</bdi>
</template>

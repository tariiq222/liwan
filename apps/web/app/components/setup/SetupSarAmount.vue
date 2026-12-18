<script setup lang="ts">
import { formatCommercialMoney } from '@liwan/commercial-ui/app/utils/commercial'

// Renders a monetary amount using the official Saudi Riyal (SAR) symbol SVG placed to the left of the numeral
// (per SAMA guidelines, in both RTL and LTR layouts). Falls back to Intl currency formatting for non-SAR currencies.
// Visual tokens are aria-hidden; a sibling .sr-only span announces the currency-qualified amount cleanly.
const props = withDefaults(defineProps<{
  minor: number
  currency?: string
  exponent?: number
  showDecimals?: 'auto' | 'always'
  period?: string
}>(), {
  currency: 'SAR',
  exponent: 2,
  showDecimals: 'auto',
  period: undefined,
})

const { locale } = useI18n()

const isSar = computed(() => props.currency.toUpperCase() === 'SAR')
const amountValue = computed(() => props.minor / (10 ** props.exponent))

const formattedNumber = computed(() => {
  const hasFraction = props.showDecimals === 'always' || (props.minor % (10 ** props.exponent) !== 0)
  const digits = hasFraction ? props.exponent : 0
  const intlLocale = locale.value.startsWith('ar') ? 'ar-SA-u-nu-latn' : 'en-US'
  return new Intl.NumberFormat(intlLocale, {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
  }).format(amountValue.value)
})

const fallbackFormatted = computed(() => formatCommercialMoney(
  { minor: props.minor, currency: props.currency, exponent: props.exponent },
  locale.value,
))

const accessibleText = computed(() => (
  props.period ? `${fallbackFormatted.value} ${props.period}` : fallbackFormatted.value
))
</script>

<template>
  <span class="inline-flex items-baseline gap-1 tabular-nums" data-testid="setup-sar-amount">
    <span v-if="isSar" dir="ltr" aria-hidden="true" class="inline-flex items-baseline gap-1" data-testid="setup-sar-visual">
      <svg
        xmlns="http://www.w3.org/2000/svg"
        viewBox="0 0 1124.14 1256.39"
        fill="currentColor"
        aria-hidden="true"
        class="inline-block h-[0.85em] w-auto shrink-0 self-center"
        data-testid="setup-sar-symbol"
      >
        <path d="M699.62,1113.02h0c-20.06,44.48-33.32,92.75-38.4,143.37l424.51-90.24c20.06-44.47,33.31-92.75,38.4-143.37l-424.51,90.24Z" />
        <path d="M1085.73,895.8c20.06-44.47,33.32-92.75,38.4-143.37l-330.68,70.33v-135.2l292.27-62.11c20.06-44.47,33.32-92.75,38.4-143.37l-330.68,70.27V66.13c-50.67,28.45-95.67,66.32-132.25,110.99v403.35l-132.25,28.11V0c-50.67,28.44-95.67,66.32-132.25,110.99v525.69l-295.91,62.88c-20.06,44.47-33.33,92.75-38.42,143.37l334.33-71.05v170.26l-358.3,76.14c-20.06,44.47-33.32,92.75-38.4,143.37l375.04-79.7c30.53-6.35,56.77-24.4,73.83-49.24l68.78-101.97v-.02c7.14-10.55,11.3-23.27,11.3-36.97v-149.98l132.25-28.11v270.4l424.53-90.28Z" />
      </svg>
      <span data-testid="setup-sar-number">{{ formattedNumber }}</span>
    </span>
    <span v-else dir="ltr" aria-hidden="true" data-testid="setup-sar-fallback">{{ fallbackFormatted }}</span>
    <span v-if="props.period" aria-hidden="true" class="text-xs font-normal text-muted" data-testid="setup-sar-period">{{ props.period }}</span>
    <span class="sr-only" data-testid="setup-sar-sr">{{ accessibleText }}</span>
  </span>
</template>

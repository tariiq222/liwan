<script setup lang="ts">
import { computed } from 'vue'
import { currencyLabel } from '../../../utils/formatCurrency'
import { formatAmount } from './formatAmount'

// One amount: tabular figures, the localized currency label after it, never split across lines.
const props = defineProps<{ amount: number; currency?: string }>()
const { locale } = useI18n()
const unit = computed(() => (props.currency ? currencyLabel(props.currency, locale.value) : ''))
</script>

<template>
  <span class="whitespace-nowrap tabular-nums"><bdi dir="ltr">{{ formatAmount(amount) }}</bdi><span v-if="unit" class="ms-1 text-muted">{{ unit }}</span></span>
</template>

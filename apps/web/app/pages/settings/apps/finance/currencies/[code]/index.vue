<script setup lang="ts">
import CurrencyRecordActions from '@/components/finance/currency/CurrencyRecordActions.vue'
import CurrencyRecordBody from '@/components/finance/currency/CurrencyRecordBody.vue'
import { useCurrencyRecord } from '@/components/finance/currency/useCurrencyRecord'

const record = useCurrencyRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.currency" #actions><CurrencyRecordActions :record="record" /></template>
    <CurrencyRecordBody :record="record" />
  </SharedRecordPage>
</template>

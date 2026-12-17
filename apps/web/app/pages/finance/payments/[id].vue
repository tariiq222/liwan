<script setup lang="ts">
import PaymentRecordActions from '@/components/finance/payments/PaymentRecordActions.vue'
import PaymentRecordAside from '@/components/finance/payments/PaymentRecordAside.vue'
import PaymentRecordBody from '@/components/finance/payments/PaymentRecordBody.vue'
import { usePaymentRecord } from '@/components/finance/payments/usePaymentRecord'

const record = usePaymentRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.payment" #actions><PaymentRecordActions :record="record" /></template>
    <PaymentRecordBody :record="record" />
    <template v-if="record.payment" #aside><PaymentRecordAside :record="record" /></template>
  </SharedRecordPage>
</template>

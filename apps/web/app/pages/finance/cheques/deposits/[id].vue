<script setup lang="ts">
import ChequeDepositRecordActions from '@/components/finance/cheques/ChequeDepositRecordActions.vue'
import ChequeDepositRecordAside from '@/components/finance/cheques/ChequeDepositRecordAside.vue'
import ChequeDepositRecordBody from '@/components/finance/cheques/ChequeDepositRecordBody.vue'
import { useChequeDepositRecord } from '@/components/finance/cheques/useChequeDepositRecord'

const record = useChequeDepositRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.deposit" #actions><ChequeDepositRecordActions :record="record" /></template>
    <ChequeDepositRecordBody :record="record" />
    <template v-if="record.deposit" #aside><ChequeDepositRecordAside :record="record" /></template>
  </SharedRecordPage>
</template>

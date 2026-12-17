<script setup lang="ts">
import ChequeRecordActions from '@/components/finance/cheques/ChequeRecordActions.vue'
import ChequeRecordAside from '@/components/finance/cheques/ChequeRecordAside.vue'
import ChequeRecordBody from '@/components/finance/cheques/ChequeRecordBody.vue'
import { useChequeRecord } from '@/components/finance/cheques/useChequeRecord'

const record = useChequeRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.cheque" #actions><ChequeRecordActions :record="record" /></template>
    <ChequeRecordBody :record="record" />
    <template v-if="record.cheque" #aside><ChequeRecordAside :record="record" /></template>
  </SharedRecordPage>
</template>

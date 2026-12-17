<script setup lang="ts">
import FxRevaluationRecordActions from '@/components/finance/currency/FxRevaluationRecordActions.vue'
import FxRevaluationRecordAside from '@/components/finance/currency/FxRevaluationRecordAside.vue'
import FxRevaluationRecordBody from '@/components/finance/currency/FxRevaluationRecordBody.vue'
import { useFxRevaluationRecord } from '@/components/finance/currency/useFxRevaluationRecord'

const record = useFxRevaluationRecord()
</script>

<template>
  <SharedRecordPage v-bind="record.header" @retry="record.retry">
    <template v-if="record.canCancel" #actions><FxRevaluationRecordActions :record="record" /></template>
    <FxRevaluationRecordBody :record="record" />
    <template v-if="record.run" #aside><FxRevaluationRecordAside :record="record" /></template>
  </SharedRecordPage>
</template>

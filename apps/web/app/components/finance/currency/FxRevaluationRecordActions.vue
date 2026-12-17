<script setup lang="ts">
import type { FxRevaluationRecordState } from './useFxRevaluationRecord'

// The header action of a revaluation: cancel it so its day can be revalued again (the latest posted run only).
defineProps<{ record: FxRevaluationRecordState }>()
const { t } = useI18n()
const hydrated = useHydrated()
</script>

<template>
  <UButton v-if="record.canCancel" color="error" variant="outline" icon="i-lucide-undo-2" :disabled="!hydrated || record.cancelling" :label="t('financeCurrency.fx.cancel.action')" data-testid="finance-fx-cancel" @click="record.cancelling = true" />
</template>

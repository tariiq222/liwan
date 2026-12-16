<script setup lang="ts">
import type { ChequeRecordState } from './useChequeRecord'

defineProps<{ record: ChequeRecordState }>()
const { t } = useI18n()
</script>

<template>
  <template v-if="record.actions">
    <UButton
      v-if="record.actions.offers('post') && !record.editing"
      color="primary"
      icon="i-lucide-check"
      :loading="record.posting"
      :disabled="!record.hydrated || record.busy || !record.actions.can('post')"
      :label="t('financeCheques.actions.post')"
      data-testid="finance-cheque-post"
      @click="record.post()"
    />
    <UButton
      v-if="record.actions.offers('edit') && !record.editing"
      color="neutral"
      variant="outline"
      icon="i-lucide-pencil"
      :disabled="!record.hydrated || record.busy || !record.actions.can('edit')"
      :label="t('app.edit')"
      data-testid="finance-cheque-edit"
      @click="record.editing = true"
    />
    <UButton
      v-if="record.actions.can('pdf')"
      color="neutral"
      variant="outline"
      icon="i-lucide-download"
      :href="record.pdfHref"
      external
      :label="t('financeCheques.actions.pdf')"
      data-testid="finance-cheque-pdf"
    />
    <SharedRowActions v-if="record.menu.length && !record.editing" :actions="record.menu" :label="t('financeCheques.actionsFor', { name: record.title })" :disabled="record.busy" />
  </template>
</template>

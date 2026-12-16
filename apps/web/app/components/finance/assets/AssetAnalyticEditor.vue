<script setup lang="ts">
import { validAssetShare, type AssetAnalyticShareDraft } from './assetAnalyticShares'

defineProps<{ disabled: boolean; error?: string; showErrors?: boolean }>()
const shares = defineModel<AssetAnalyticShareDraft[]>({ required: true })
const { t } = useI18n()
const id = useId()
const { available, query } = useRecordPicker('cost-center')
const items = computed(() => (query.data.value ?? [])
  .filter(account => !shares.value.some(share => share.accountId === account.id))
  .map(account => ({ value: account.id, label: account.name })))

function add(accountId: number | undefined) {
  const account = items.value.find(item => item.value === accountId)
  if (account) shares.value = [...shares.value, { accountId: account.value, label: account.label, percent: shares.value.length ? '' : '100' }]
}
</script>

<template>
  <fieldset class="grid gap-2" data-testid="finance-asset-analytics">
    <legend class="mb-2 text-sm font-medium text-highlighted">{{ t('financeAssets.analytic.title') }}</legend>
    <p v-if="error" role="alert" class="text-sm text-error">{{ error }}</p>
    <UFormField v-if="available" :label="t('financeAssets.analytic.add')" :name="`${id}-account`" :error="query.error.value ? t('financeAssets.analytic.loadError') : undefined">
      <USelectMenu :id="`${id}-account`" :items="items" value-key="value" class="w-full" :search-input="{ placeholder: t('app.search') }" :placeholder="t('financeAssets.analytic.pick')" :disabled="disabled || query.isPending.value" :loading="query.isFetching.value" @update:model-value="add" />
    </UFormField>
    <div v-for="(share, index) in shares" :key="share.accountId" class="flex items-end gap-2">
      <UFormField class="min-w-0 flex-1" :label="t('financeAssets.analytic.percent', { name: share.label })" :name="`${id}-${share.accountId}`" :error="showErrors && !validAssetShare(share.percent) ? t('financeAssets.analytic.percentInvalid') : undefined">
        <UInput :id="`${id}-${share.accountId}`" :model-value="share.percent" inputmode="decimal" class="w-full tabular-nums" :disabled="disabled" @update:model-value="shares = shares.map((row, i) => i === index ? { ...row, percent: $event } : row)" />
      </UFormField>
      <UButton type="button" color="neutral" variant="outline" icon="i-lucide-x" :aria-label="t('financeAssets.analytic.remove', { name: share.label })" :disabled="disabled" @click="shares = shares.filter(row => row.accountId !== share.accountId)" />
    </div>
  </fieldset>
</template>

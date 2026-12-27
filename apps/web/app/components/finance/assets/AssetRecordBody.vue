<script setup lang="ts">
import AssetDisposePanel from './AssetDisposePanel.vue'
import AssetBoardPanel from './AssetBoardPanel.vue'
import AssetForm from './AssetForm.vue'
import { assetDraftFromRecord } from './assetDraft'
import FinanceBlockedNotice from '../FinanceBlockedNotice.vue'
import type { AssetRecordState } from './useAssetRecord'

// The main column of an asset's record page: the inline message and confirmation of its actions, the disposal form, the note, then the board, or the draft's editor while it is being edited.
defineProps<{ record: AssetRecordState }>()
const { t } = useI18n()
</script>

<template>
  <UAlert v-if="record.actionError && record.confirming !== 'reverseLine'" role="alert" color="error" variant="subtle" :title="record.actionError" data-testid="finance-asset-action-error" />
  <template v-if="record.asset">
    <FinanceBlockedNotice v-if="record.actions" :reasons="record.actions.reasons" />
    <SharedInlineConfirm
      v-if="record.confirming === 'validate'"
      color="primary"
      :title="t('financeAssets.confirm.validate', { name: record.asset.name })"
      :description="t('financeAssets.confirm.validateHint')"
      :confirm-label="t('financeAssets.actions.validate')"
      :pending="record.busy"
      :disabled="!record.hydrated"
      @confirm="record.applyValidation()"
      @cancel="record.confirming = null"
    />
    <SharedInlineConfirm
      v-if="record.confirming === 'delete'"
      color="error"
      :title="t('financeAssets.confirm.delete', { name: record.asset.name })"
      :description="t('financeAssets.confirm.deleteHint')"
      :confirm-label="t('financeAssets.actions.delete')"
      :pending="record.busy"
      :disabled="!record.hydrated"
      @confirm="record.applyDelete()"
      @cancel="record.confirming = null"
    />
    <SharedInlineConfirm
      v-if="record.confirming === 'resetToDraft'"
      color="warning"
      :title="t('financeAssets.confirm.resetToDraft', { name: record.asset.name })"
      :description="t('financeAssets.confirm.resetToDraftHint')"
      :confirm-label="t('financeAssets.actions.resetToDraft')"
      :pending="record.busy"
      :disabled="!record.hydrated || record.busy || !record.actions?.can('reset_to_draft')"
      data-testid="finance-asset-reset-confirm"
      @confirm="record.applyReset()"
      @cancel="record.confirming = null"
    />
    <AssetDisposePanel v-if="record.disposing && record.actions?.can('dispose')" :asset="record.asset" @done="record.disposing = false" @cancel="record.disposing = false" />
    <AssetForm
      v-if="record.editing && record.actions?.can('edit')"
      :record-id="record.asset.id"
      :initial="assetDraftFromRecord(record.asset)"
      :initial-partner="record.asset.partner"
      :bill-linked="record.asset.bill_linked"
      :back-to="record.backTo"
      @saved="record.editing = false"
      @cancel="record.editing = false"
    />
    <template v-else>
      <SharedRecordSection v-if="record.asset.note" variant="tinted" :title="t('financeAssets.record.note')" data-testid="finance-asset-note">
        <p class="whitespace-pre-line text-sm">{{ record.asset.note }}</p>
      </SharedRecordSection>
      <SharedInlineConfirm
        v-if="record.confirming === 'reverseLine' && record.reverseLine"
        color="warning"
        :title="t('financeAssets.confirm.reverseLine', { date: record.reverseLine.date })"
        :description="t('financeAssets.confirm.reverseLineHint')"
        :confirm-label="t('financeAssets.actions.reverseLine')"
        :pending="record.busy"
        :disabled="!record.hydrated || record.busy || !record.actions?.can('reverse_last_depreciation')"
        data-testid="finance-asset-reverse-confirm"
        @confirm="record.applyReverse()"
        @cancel="record.confirming = null; record.actionError = ''"
      >
        <div class="liwan-auto-grid mt-3">
          <UFormField :label="t('financeAssets.board.reverseDate')" :help="t('financeAssets.board.reverseDateHint')" name="finance-asset-reverse-date" :error="record.reverseDateError || undefined">
            <SharedDateField id="finance-asset-reverse-date" v-model="record.reverseDate" :disabled="record.busy" />
          </UFormField>
          <UFormField :label="t('financeAssets.correct.reason')" name="finance-asset-reverse-reason">
            <UInput id="finance-asset-reverse-reason" v-model="record.reverseReason" class="w-full" maxlength="255" :disabled="record.busy" />
          </UFormField>
        </div>
        <UAlert v-if="record.actionError" class="mt-3" role="alert" color="error" variant="subtle" :title="record.actionError" data-testid="finance-asset-action-error" />
      </SharedInlineConfirm>
      <AssetBoardPanel :asset="record.asset" :disabled="!record.hydrated || record.busy || !!record.confirming || record.disposing" @reverse="record.askReverse" />
    </template>
  </template>
</template>

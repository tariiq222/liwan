<script setup lang="ts">
import AssetCorrectForm from '@/components/finance/assets/AssetCorrectForm.vue'
import { ASSETS_PATH, assetRecordPath } from '@/components/finance/assets/assetPaths'
import { readFinanceActions } from '@/components/finance/financeActions'
import { useFinanceAsset } from '@/composables/finance/useFinanceAssets'
import { recordParentTo } from '@/utils/recordListOrigin'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const id = computed(() => Number(route.params.id))
const validId = computed(() => Number.isSafeInteger(id.value) && id.value > 0)
const canManage = computed(() => can('finance.assets.manage'))
const query = useFinanceAsset(() => validId.value && canManage.value ? id.value : null)
const asset = computed(() => query.data.value)
const allowsCorrection = computed(() => !!asset.value && readFinanceActions(asset.value).can('correct'))
const saving = ref(false)
const backTo = computed(() => validId.value ? recordParentTo(assetRecordPath(id.value), {
  ...route.query, listOrigin: route.query.listOrigin ?? route.query.returnTo ?? null,
}, [ASSETS_PATH], route.hash) : ASSETS_PATH)
const saved = () => navigateTo(backTo.value, { replace: true })
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('financeAssets.correct.title')" :description="asset?.name" :back-to="backTo" />
    <SharedForbiddenState v-if="!canManage" :description="t('financeAssets.forbidden')" />
    <SharedPageState v-else :loading="query.isLoading.value" :error="saving ? null : query.error.value" :empty="!asset" :empty-text="t('errors.notFound')" @retry="query.refetch">
      <AssetCorrectForm v-if="asset && (allowsCorrection || saving)" :key="asset.id" v-model:saving="saving" :asset="asset" :back-to="backTo" @saved="saved" />
      <UAlert v-else color="warning" variant="subtle" :title="t('financeAssets.errors.invalidState')" />
    </SharedPageState>
  </SharedPageContainer>
</template>

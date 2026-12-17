<script setup lang="ts">
import { safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import FiscalPositionEditor from '@/components/finance/records/FiscalPositionEditor.vue'
import { canEditFiscalPosition, isAncestorFiscalPosition } from '@/components/finance/records/fiscalPositionForms'
import { useFiscalPosition } from '@/composables/finance/useFiscalPositions'
import { queryPositiveInt } from '@/utils/routeQuery'

const LIST_PATH = '/settings/apps/finance/fiscal-positions'
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const route = useRoute()
const router = useRouter()
const canManage = computed(() => can('finance.taxes.manage'))
const id = computed(() => queryPositiveInt(route.params.id))
const query = useFiscalPosition(id, canManage)
const recordPath = computed(() => id.value ? `${LIST_PATH}/${id.value}` : LIST_PATH)
const backTo = computed(() => safeReturnTo(route.query.returnTo, recordPath.value, [LIST_PATH]))
const canEditLoaded = computed(() => !!query.data.value && canEditFiscalPosition(query.data.value, me.value, canManage.value))
const isAncestorOwned = computed(() => !!query.data.value && isAncestorFiscalPosition(query.data.value, me.value))
const editorEpoch = ref(0)
async function reloadPosition() {
  await query.refetch()
  editorEpoch.value += 1
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader
      :title="t('financeRecords.fiscalPositions.editTitle')"
      :back-to="backTo"
      :back-label="t('financeRecords.fiscalPositions.title')"
    />
    <SharedForbiddenState v-if="!canManage" :description="t('financeRecords.forbidden')" />
    <SharedPageState
      v-else
      :loading="id !== null && query.isPending.value"
      :error="id === null ? { status: 404 } : query.error.value"
      @retry="query.refetch()"
    >
      <SharedForbiddenState
        v-if="query.data.value && !canEditLoaded"
        :description="t(isAncestorOwned ? 'financeRecords.fiscalPositions.ancestorReadOnly' : 'financeRecords.forbidden')"
      />
      <SharedFormSection v-else-if="query.data.value" panel>
        <FiscalPositionEditor
          :key="`${query.data.value.id}-${editorEpoch}`"
          :position="query.data.value"
          @done="router.replace(backTo)"
          @cancel="router.push(backTo)"
          @reload="reloadPosition"
        />
      </SharedFormSection>
    </SharedPageState>
  </SharedPageContainer>
</template>

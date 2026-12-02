<script setup lang="ts">
import type { CrmOpportunityCreate } from '@liwan/contracts'
import CrmOpportunityForm from '@/components/crm/opportunity/CrmOpportunityForm.vue'
import CrmOpportunityList from '@/components/crm/opportunity/CrmOpportunityList.vue'
import { useCrmSourceChoices, useCrmStageChoices } from '@/composables/crm/useCrmLists'
import { useCrmCreateAccess } from '@/composables/crm/useCrmAccess'
import { useCrmTerms } from '@/composables/crm/useCrmTerms'
import { useCreateCrmOpportunity, useCrmOpportunityActions } from '@/composables/crm/useOpportunities'
import { canWorkOpportunity } from '@/utils/crmBoardMove'
import { CRM_LIST_PATH, movableStages, safeCrmReturnTo } from '@/utils/crmOpportunity'

const route = useRoute()
const { t } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const toast = useToast()
const { term } = useCrmTerms()
const backTo = computed(() => safeCrmReturnTo(route.query.returnTo, CRM_LIST_PATH))
const sources = useCrmSourceChoices()
const stages = useCrmStageChoices()
const create = useCreateCrmOpportunity()
const actions = useCrmOpportunityActions()
const openStages = computed(() => movableStages(stages.data.value?.items ?? []))
const presetStageId = computed(() => {
  const raw = Array.isArray(route.query.stage_id) ? route.query.stage_id[0] : route.query.stage_id
  const parsed = Number(raw)
  if (!Number.isSafeInteger(parsed) || parsed <= 0) return undefined
  return openStages.value.some(stage => stage.id === parsed) ? parsed : undefined
})
const title = computed(() => t('crm.opportunities.list.new', { term: term('opportunity', 'one') }))
const { canCreate, manualOnly, pending } = useCrmCreateAccess()

async function save(body: CrmOpportunityCreate, stageId?: number) {
  const created = await create.mutateAsync(body)
  if (
    stageId
    && stageId !== created.stage?.id
    && canWorkOpportunity(created, { work: can('crm.leads.work'), assign: can('crm.leads.assign'), userId: me.value?.id })
  ) {
    try {
      return await actions.patch.mutateAsync({ id: created.id, body: { stage_id: stageId } })
    } catch {
      toast.add({ title: t('crm.opportunities.form.stageMoveFailed'), color: 'warning' })
    }
  }
  return created
}
</script>

<template>
  <SharedListPage :title="term('opportunity', 'other')" hide-header>
    <CrmOpportunityList background />
  </SharedListPage>
  <SharedCreatePanel :title="title" :back-to="backTo">
    <SharedLoadingSkeleton v-if="pending" />
    <CrmOpportunityForm
      v-else-if="canCreate"
      :sources="sources.data.value?.items ?? []"
      :stages="openStages"
      :preset-stage-id="presetStageId"
      :can-set-stage="can('crm.leads.work')"
      :can-assign="can('crm.leads.assign')"
      :save="save"
      :cancel-to="backTo"
      @saved="opportunity => navigateTo({ path: `${CRM_LIST_PATH}/${opportunity.id}`, query: { returnTo: backTo } }, { replace: true })"
    />
    <SharedForbiddenState v-else :description="manualOnly ? t('crm.opportunities.createManualOnly') : undefined" data-testid="crm-create-forbidden" />
  </SharedCreatePanel>
</template>

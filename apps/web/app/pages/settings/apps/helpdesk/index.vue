<script setup lang="ts">
import { useHelpdeskSettings } from '@/composables/helpdesk/useHelpdesk'
import { useHelpdeskResources } from '@/composables/helpdesk/useHelpdeskResources'
import { useHelpdeskIntakes, useHelpdeskRequestTypes } from '@/composables/helpdesk/useHelpdeskIntake'
import { useHelpdeskSla } from '@/composables/helpdesk/useHelpdeskSla'
import HelpdeskIntakesSection from '@/components/helpdesk/settings/HelpdeskIntakesSection.vue'
import HelpdeskPolicyCard from '@/components/helpdesk/settings/HelpdeskPolicyCard.vue'
import HelpdeskRequestTypesSection from '@/components/helpdesk/settings/HelpdeskRequestTypesSection.vue'
import HelpdeskSlaSection from '@/components/helpdesk/settings/HelpdeskSlaSection.vue'
import HelpdeskStagesSection from '@/components/helpdesk/settings/HelpdeskStagesSection.vue'
import HelpdeskTeamsSection from '@/components/helpdesk/settings/HelpdeskTeamsSection.vue'
import HelpdeskValueListSection from '@/components/helpdesk/settings/HelpdeskValueListSection.vue'

// The Support Desk settings under the customer-support domain: domain tabs switch between Customer Messages and
// Helpdesk when both are visible; inside helpdesk, three calm tabs (teams/workflow, SLA/intakes, settings policy)
// stay mounted via v-show so unsaved policy drafts survive tab switches. Reading needs `helpdesk.settings.read`,
// saving `helpdesk.settings.manage`.
const { t } = useI18n()
const domain = useSettingsDomain('customer-support')
const { parts, shows, tabItems, inTab } = useSettingsPage('helpdesk')
const { can } = useAccess()
const domainTabs = computed(() => domain.buildTabs([
  {
    id: 'inbox',
    labelKey: 'settings.domains.customer-support.tabs.inbox',
    to: domain.pageTarget('inbox') ?? '/settings/apps/inbox',
    visible: domain.hasPage('inbox'),
    active: false,
  },
  {
    id: 'helpdesk',
    labelKey: 'settings.domains.customer-support.tabs.helpdesk',
    to: domain.pageTarget('helpdesk') ?? '/settings/apps/helpdesk',
    visible: domain.hasPage('helpdesk'),
    active: true,
  },
]))
const canRead = () => can('helpdesk.settings.read')
const settings = useHelpdeskSettings(canRead)
const resources = useHelpdeskResources(canRead)
const sla = useHelpdeskSla(canRead)
const intakes = useHelpdeskIntakes(canRead)
const requestTypes = useHelpdeskRequestTypes(canRead)
const canManage = computed(() => can('helpdesk.settings.manage'))
const activeStages = computed(() => (resources.data.value?.stages ?? []).filter(row => row.active))
const activeTeams = computed(() => (resources.data.value?.teams ?? []).filter(row => row.active))

async function reloadSettings() {
  const result = await settings.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="domain.title.value || t('helpdesk.title')"
      :description="domainTabs.length ? domain.description.value : undefined"
    />
    <SharedForbiddenState v-if="!parts.length" :description="t('errors.forbidden')" />
    <template v-else>
      <SharedRouteTabs
        v-if="domainTabs.length"
        :items="domainTabs"
        :ariaLabel="domain.title.value || t('settings.domains.customer-support.title')"
      />
      <SharedRouteTabs
        v-if="tabItems.length"
        :variant="domainTabs.length ? 'pill' : 'underline'"
        :items="tabItems"
        :ariaLabel="t('helpdesk.title')"
      />
      <SharedPageState :loading="settings.isLoading.value" :error="settings.data.value ? null : settings.error.value" :empty="!settings.data.value" @retry="settings.refetch">
        <div v-show="inTab('teams')" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-teams-workflow">
          <template v-if="resources.data.value">
            <section v-if="shows('teams')" id="teams" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
              <HelpdeskTeamsSection :rows="resources.data.value.teams" :can-edit="canManage" />
            </section>
            <section v-if="shows('workflow')" id="workflow" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
              <HelpdeskStagesSection :rows="resources.data.value.stages" :teams="resources.data.value.teams" :can-edit="canManage" />
              <HelpdeskValueListSection kind="categories" :rows="resources.data.value.categories" :can-edit="canManage" />
              <HelpdeskValueListSection kind="tags" :rows="resources.data.value.tags" :can-edit="canManage" />
              <HelpdeskValueListSection kind="channels" :rows="resources.data.value.channels" :can-edit="canManage" />
              <HelpdeskValueListSection kind="types" :rows="resources.data.value.types" :can-edit="canManage" />
            </section>
          </template>
        </div>
        <div v-show="inTab('sla')" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-sla-intakes">
          <template v-if="resources.data.value">
            <section v-if="shows('sla') && sla.data.value" id="sla" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
              <HelpdeskSlaSection
                :rows="sla.data.value.items"
                :stages="resources.data.value.stages"
                :teams="resources.data.value.teams"
                :categories="resources.data.value.categories"
                :tags="resources.data.value.tags"
                :can-edit="canManage"
              />
            </section>
            <section v-if="shows('intakes') && intakes.data.value && requestTypes.data.value" id="intakes" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
              <HelpdeskIntakesSection :rows="intakes.data.value.items" :can-edit="canManage" />
              <HelpdeskRequestTypesSection :rows="requestTypes.data.value.items" :can-edit="canManage" />
            </section>
          </template>
        </div>
        <div v-show="inTab('policy')" class="grid gap-(--liwan-gap-card)" data-testid="settings-panel-settings">
          <section v-if="shows('policy') && settings.data.value" id="policy" class="liwan-settings-anchor grid gap-(--liwan-gap-card)">
            <HelpdeskPolicyCard
              :settings="settings.data.value"
              :stages="activeStages"
              :teams="activeTeams"
              :can-edit="canManage"
              :reload-settings="reloadSettings"
            />
          </section>
        </div>
      </SharedPageState>
    </template>
  </SharedSettingsPage>
</template>

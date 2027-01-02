<script setup lang="ts">
import BranchStrictCard from '@/components/access/branches/BranchStrictCard.vue'
import SettingsPreviewCard from '@/components/settings/SettingsPreviewCard.vue'
import SettingsPreviewList from '@/components/settings/SettingsPreviewList.vue'
import { useAdminAuditLog } from '@/composables/useAdminAudit'
import SelfGrantPolicyCard from '@/components/access/SelfGrantPolicyCard.vue'
import { useAccessPolicy } from '@/composables/useAccessPolicy'
import SupportAccessCard from '@/components/access/support/SupportAccessCard.vue'
import { useSupportAccess } from '@/composables/useSupportAccess'
import { useBranchPolicy } from '@/composables/useBranchAccess'
import { useAdminRoles } from '@/composables/useAdminRoles'
import { useAdminUsers } from '@/composables/useAdminUsers'
import { AUDIT_ACTION_LABELS } from '@/components/access/audit/auditActionLabels'
import { eventPreview, rolePreview, userPreview } from '@/utils/settingsPreview'

// The team & permissions domain: three calm tabs (People & Roles, Branches & Isolation, Settings). Cards stay mounted
// with v-show so unsaved drafts in access policy, support access and branch strictness cards survive tab switches.
const PREVIEW_ROWS = 5
const { t, te, locale } = useI18n()
const labels = computed(() => ({ t, te, locale: locale.value }))
const { parts, shows, tabItems, inTab } = useSettingsPage('team')
const { title, description, icon } = useSettingsDomain('team')
const { can, canView } = useAccess()
// The branches row names the company type chosen for the tenant; the policy is read only by those who may edit it.
const policy = useBranchPolicy(() => shows('branches') && can('access.users.assign_roles') && can('access.roles.read'))
const presetLabel = computed(() => policy.data.value ? t(`access.branches.presets.${policy.data.value.preset === 'custom' ? 'customName' : policy.data.value.preset}`) : '')
// Per-application branch isolation switches (owned by the foundation BranchStrictCard; each hides when unavailable).
const canReadHrStrict = computed(() => canView('hr.employees.manage'))
const canEditHrStrict = computed(() => can('hr.employees.manage'))
const canReadPayrollStrict = computed(() => can('hr.payroll.read'))
const canEditPayrollStrict = computed(() => can('hr.payroll.config'))
const canReadFinanceStrict = computed(() => can('finance.setup.read'))
const canEditFinanceStrict = computed(() => can('finance.setup.manage'))
const canReadHealthcareStrict = computed(() => canView('healthcare.settings.manage'))
const canEditHealthcareStrict = computed(() => can('healthcare.settings.manage'))
const canReadAnyBranchStrict = computed(() => canReadHrStrict.value || canReadPayrollStrict.value || canReadFinanceStrict.value || canReadHealthcareStrict.value)
const accessPolicy = useAccessPolicy(() => shows('access-policy'))
const canChangePolicy = computed(() => can('access.users.assign_roles') && can('settings.company.manage'))
async function reloadAccessPolicy() {
  const result = await accessPolicy.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
const supportAccess = useSupportAccess(() => shows('support-access'))
async function reloadSupportAccess() {
  const result = await supportAccess.refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error(t('errors.generic'))
  return result.data
}
const usersQuery = ref('')
const rolesQuery = ref('')
const users = useAdminUsers(computed(() => ({ limit: PREVIEW_ROWS, q: usersQuery.value.trim() || undefined })), () => shows('users'))
const roles = useAdminRoles(computed(() => ({ limit: PREVIEW_ROWS, q: rolesQuery.value.trim() || undefined })), () => shows('roles'))
const events = useAdminAuditLog({ limit: PREVIEW_ROWS }, () => shows('access-log'))
const userRows = computed(() => (users.data.value?.items ?? []).map(user => userPreview(user, labels.value)))
const roleRows = computed(() => (roles.data.value?.items ?? []).map(role => rolePreview(role, labels.value)))
const eventRows = computed(() => (events.data.value?.items ?? []).map(event => eventPreview(event, t(AUDIT_ACTION_LABELS[event.action]), labels.value)))
const latestDescription = (shown: number, total: number | undefined) => total !== undefined && shown > 0 ? t('settings.preview.latestOf', { shown, total }) : undefined
const showingDescription = (shown: number, total: number | undefined) => total !== undefined && shown > 0 ? t('settings.preview.showingOf', { shown, total }) : undefined
const usersDescription = computed(() => latestDescription(userRows.value.length, users.data.value?.total))
const rolesDescription = computed(() => showingDescription(roleRows.value.length, roles.data.value?.total))
const eventsDescription = computed(() => latestDescription(eventRows.value.length, events.data.value?.total))
const usersSearchPlaceholder = computed(() => {
  const total = users.data.value?.total
  return total !== undefined && total > 0
    ? t('settings.preview.searchUsersCount', { count: total }, total)
    : t('access.users.filters.searchNameLogin')
})
const rolesSearchPlaceholder = computed(() => {
  const total = roles.data.value?.total
  return total !== undefined && total > 0
    ? t('settings.preview.searchRolesCount', { count: total }, total)
    : t('access.roles.filters.search')
})
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="title" :description="description" :icon="icon" />
    <SharedForbiddenState v-if="!parts.length" :description="t('access.forbidden')" />
    <template v-else>
      <SharedRouteTabs v-if="tabItems.length" :items="tabItems" :ariaLabel="t('settings.domains.team.title')" />
      <section v-if="shows('users')" v-show="inTab('users')" id="users" class="liwan-settings-anchor">
        <SettingsPreviewCard v-model:search="usersQuery" :search-placeholder="usersSearchPlaceholder" search-test-id="team-users-search" :title="t('access.users.title')" :description="usersDescription" :all-label="t('settings.preview.allUsers')" all-to="/settings/team/users" test-id="team-users-preview">
          <template v-if="can('access.users.grant')" #actions>
            <UButton to="/settings/team/users/new" size="sm" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('access.users.grantAccount')" data-testid="team-user-new" />
          </template>
          <SettingsPreviewList :items="userRows" :loading="users.isLoading.value" :error="users.error.value" :empty-text="t('access.users.empty')" empty-icon="i-lucide-users" @retry="users.refetch" />
        </SettingsPreviewCard>
      </section>
      <section v-if="shows('roles')" v-show="inTab('roles')" id="roles" class="liwan-settings-anchor">
        <SettingsPreviewCard v-model:search="rolesQuery" :search-placeholder="rolesSearchPlaceholder" search-test-id="team-roles-search" :title="t('access.roles.title')" :description="rolesDescription" :all-label="t('settings.preview.allRoles')" all-to="/settings/team/roles" test-id="team-roles-preview">
          <template v-if="can('access.roles.manage')" #actions>
            <UButton to="/settings/team/roles/new" size="sm" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('access.roles.create')" data-testid="team-role-new" />
          </template>
          <SettingsPreviewList :items="roleRows" :loading="roles.isLoading.value" :error="roles.error.value" :empty-text="t('access.roles.empty')" empty-icon="i-lucide-shield" @retry="roles.refetch" />
        </SettingsPreviewCard>
      </section>
      <section v-if="shows('branches')" v-show="inTab('branches')" id="branches" class="liwan-settings-anchor grid gap-(--liwan-gap-section)">
        <SharedSettingsNavList :title="t('access.branches.title')">
          <SharedSettingsNavRow
            :label="t('access.branches.configure')"
            :summary="presetLabel ? t('access.branches.currentPreset', { preset: presetLabel }) : t('access.branches.description')"
            icon="i-lucide-git-branch"
            tint="indigo"
            to="/settings/team/branches"
            test-id="team-branches-configure"
          />
        </SharedSettingsNavList>
        <SharedSettingsSection
          v-if="canReadAnyBranchStrict"
          id="branch-isolation"
          :title="t('settings.domains.common.branchIsolationTitle')"
          :description="t('settings.domains.common.branchIsolationDescription')"
          data-testid="team-branch-isolation"
        >
          <BranchStrictCard scope="hr" path="/api/v1/hr/branch-strictness" :can-read="canReadHrStrict" :can-edit="canEditHrStrict" />
          <BranchStrictCard scope="payroll" path="/api/v1/hr/payroll/branch-strictness" :can-read="canReadPayrollStrict" :can-edit="canEditPayrollStrict" />
          <BranchStrictCard scope="finance" path="/api/v1/finance/branch-strictness" :can-read="canReadFinanceStrict" :can-edit="canEditFinanceStrict" />
          <BranchStrictCard scope="healthcare" path="/api/v1/healthcare/branch-strictness" :can-read="canReadHealthcareStrict" :can-edit="canEditHealthcareStrict" />
          <BranchStrictCard scope="healthcare_records" path="/api/v1/healthcare/records/branch-strictness" :can-read="canReadHealthcareStrict" :can-edit="canEditHealthcareStrict" />
        </SharedSettingsSection>
      </section>
      <section v-if="shows('access-policy')" v-show="inTab('access-policy')" id="access-policy" class="liwan-settings-anchor">
        <SharedPageState :loading="accessPolicy.isLoading.value" :error="accessPolicy.error.value" @retry="accessPolicy.refetch()">
          <SelfGrantPolicyCard v-if="accessPolicy.data.value" :policy="accessPolicy.data.value" :can-edit="canChangePolicy" :reload-policy="reloadAccessPolicy" />
        </SharedPageState>
      </section>
      <section v-if="shows('support-access')" v-show="inTab('support-access')" id="support-access" class="liwan-settings-anchor">
        <SharedPageState :loading="supportAccess.isLoading.value" :error="supportAccess.error.value" @retry="supportAccess.refetch()">
          <SupportAccessCard v-if="supportAccess.data.value" :access="supportAccess.data.value" :can-edit="canChangePolicy" :reload-access="reloadSupportAccess" />
        </SharedPageState>
      </section>
      <section v-if="shows('access-log')" v-show="inTab('access-log')" id="access-log" class="liwan-settings-anchor">
        <SettingsPreviewCard :title="t('access.audit.title')" :description="eventsDescription" :all-label="t('settings.preview.allAccessLog')" all-to="/settings/team/access-log" test-id="team-access-log-preview">
          <SettingsPreviewList :items="eventRows" :loading="events.isLoading.value" :error="events.error.value" :empty-text="t('access.audit.empty')" empty-icon="i-lucide-history" @retry="events.refetch" />
        </SettingsPreviewCard>
      </section>
    </template>
  </SharedSettingsPage>
</template>

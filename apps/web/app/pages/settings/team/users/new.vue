<script setup lang="ts">
import type { ActionStep } from '@liwan/ui/app/composables/useActionSteps'
import type SharedActionModal from '@liwan/ui/app/components/shared/layout/ActionModal.vue'
import { ApiError } from '@/composables/useApi'
import { owningListBack } from '@/utils/recordListOrigin'
import { accessErrorMessage, membershipErrorMessage } from '@/utils/accessErrors'
import EmployeeAccountPicker from '@/components/access/users/EmployeeAccountPicker.vue'
import { useAdminUser, useAdminUserSeats, useGrantAdminAccount, useReactivateAdminUser, useUpdateAdminUserAccess } from '@/composables/useAdminUsers'
import { useEmployeeAccountBridge, useGrantEmployeeAccount } from '@/composables/useEmployeeAccounts'
import RoleCheckboxes, { type RoleOption } from '@/components/access/users/RoleCheckboxes.vue'
import ExistingAccountConfirm from '@/components/access/users/ExistingAccountConfirm.vue'
import { heldRoleOptions, heldRoles } from '@/components/access/memberRoles'
import { useAddMembership } from '@/composables/useMemberships'
import { ExistingAccountDetailsSchema, type EmployeeAccountCandidate, type MembershipCompany } from '@liwan/contracts'
import { useAdminPermissionCatalog, useAdminRoleDetails, useAdminRoles } from '@/composables/useAdminRoles'
import { adminListQuery } from '@/composables/adminSettingsPaths'

type UserGrantStep = 'account' | 'roles'

const { t, locale } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const { me } = useMe()
const forbidden = computed(() => !can('access.users.grant'))
const route = useRoute()
const router = useRouter()
const sourcePaths = useRecordListPaths(['/settings/team/users'])
const backTo = computed(() => router.resolve(owningListBack({ ...adminListQuery(route.query, ['q', 'status', 'role_id', 'department_id', 'offset']), returnTo: route.query.returnTo ?? null }, sourcePaths.value, route.hash)).fullPath)
const requestedEmployeeId = Number(route.query.employee_id)
const hasRequestedEmployee = Number.isInteger(requestedEmployeeId) && requestedEmployeeId > 0
const bridge = useEmployeeAccountBridge()
// «حساب جديد» is the default. «من موظف» exists only with the bridge, and `?employee_id=` opens it.
type Mode = 'account' | 'employee'
const chosenMode = ref<Mode>()
const mode = computed<Mode>(() => bridge.available.value && (chosenMode.value ?? (hasRequestedEmployee ? 'employee' : 'account')) === 'employee' ? 'employee' : 'account')
const modeItems = computed(() => [{ value: 'account', label: t('access.users.modeAccount') }, { value: 'employee', label: t('access.users.modeEmployee') }])
const roles = useAdminRoles({}, computed(() => !forbidden.value && can('access.roles.read')))
const grant = useGrantAdminAccount()
const grantFromEmployee = useGrantEmployeeAccount()
const addMembership = useAddMembership()
const reactivate = useReactivateAdminUser()
const updateAccess = useUpdateAdminUserAccess()
const employeeId = ref<number | undefined>(hasRequestedEmployee ? requestedEmployeeId : undefined)
const selectedCandidate = ref<EmployeeAccountCandidate>()
const name = ref('')
const login = ref('')
const selectedRoleIds = ref<number[]>([])
const errorKey = ref('')
const saved = ref(false)
// What the last send was for, once it went out: the confirmation names this address.
const sent = ref<{ id: number; email: string; reactivated: boolean } | null>(null)
// The typed email belongs to an account of the organisation whose home is another company: the person adding it confirms first.
const existing = ref<{ name: string; homeCompany: MembershipCompany } | null>(null)
const membershipError = ref('')
const added = ref<{ name: string } | null>(null)
const dirty = computed(() => !saved.value && (name.value !== '' || login.value !== '' || (mode.value === 'employee' && employeeId.value !== undefined) || selectedRoleIds.value.length > 0))
const stoppedUserId = computed<number | null>(() => mode.value === 'employee' && selectedCandidate.value?.user_id != null && selectedCandidate.value.access_active === false ? selectedCandidate.value.user_id : null)
const existingUser = useAdminUser(stoppedUserId, computed(() => !forbidden.value && stoppedUserId.value !== null))
// A stopped account comes back with the roles it holds, so each of them is shown, offered or not.
const availableRoles = computed<RoleOption[]>(() => heldRoleOptions(
  roles.data.value?.items ?? [],
  undefined,
  heldRoles(existingUser.data.value?.assignments ?? []),
  selectedRoleIds.value,
  { disabled: t('access.roles.disabledExistingAssignments'), closed: t('access.roles.closedApplication') },
).map((role) => ({ ...role, description: [t('access.roles.companyScope')] })))
const catalog = useAdminPermissionCatalog(computed(() => !forbidden.value && can('access.roles.read')))
const permissionLabels = computed(() => new Map<string, string>((catalog.data.value?.items ?? []).map((permission) => [permission.key, permission.label[locale.value === 'ar' ? 'ar' : 'en'] ?? permission.label.ar])))
const roleDetails = useAdminRoleDetails(selectedRoleIds, computed(() => !forbidden.value && can('access.roles.read')))
// A key outside the loaded catalog belongs to a closed application and says so.
const selectedCapabilities = computed(() => catalog.data.value ? [...new Set((roleDetails.data.value ?? []).flatMap((role) => role.permissions))].map((key) => permissionLabels.value.get(key) ?? t('access.roles.closedPermission', { key })) : [])
const capabilitiesError = computed(() => selectedRoleIds.value.length ? catalog.error.value ?? roleDetails.error.value : null)
function retryCapabilities() {
  if (catalog.error.value) void catalog.refetch()
  if (roleDetails.error.value) void roleDetails.refetch()
}
const isReactivation = computed(() => stoppedUserId.value !== null)
const employeeBlocked = computed(() => !selectedCandidate.value || (selectedCandidate.value.user_id !== null && selectedCandidate.value.access_active !== false))
const loginInvalid = computed(() => login.value.trim() !== '' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(login.value.trim()))
const loginMissing = computed(() => login.value.trim() === '' || loginInvalid.value)
// A stopped account keeps its own login, so only a new account needs an address here.
const identityMissing = computed(() => mode.value === 'employee' ? employeeBlocked.value || (!isReactivation.value && loginMissing.value) : name.value.trim() === '' || loginMissing.value)
// A pending invitation holds a seat, and so does a reactivated account: the form shows which seat this one is. At the limit the request still goes out:
// an existing account of the organisation takes no seat and reaches the confirm step, and a new one gets the server's seat-limit refusal.
const seats = useAdminUserSeats(computed(() => !forbidden.value))
const seatLimit = computed(() => seats.data.value?.limit ?? null)
const seatNumber = computed(() => (seats.data.value?.used ?? 0) + 1)
const atSeatLimit = computed(() => seatLimit.value !== null && (seats.data.value?.used ?? 0) >= seatLimit.value)
const busy = computed(() => addMembership.isPending.value || grant.isPending.value || grantFromEmployee.isPending.value || reactivate.isPending.value || updateAccess.isPending.value)

const step = ref<UserGrantStep>('account')
const modalRef = ref<InstanceType<typeof SharedActionModal> | null>(null)
const accountAttempted = ref(false)
const rolesAttempted = ref(false)
const showForm = computed(() => !forbidden.value && !sent.value && !added.value && !existing.value)

const modalStep = computed<string>({
  get: () => step.value,
  set: (next) => {
    if (next === 'account' || next === 'roles') step.value = next
  },
})

const nameError = computed(() => (accountAttempted.value && mode.value === 'account' && name.value.trim() === '' ? t('settings.teamUsers.nameRequired') : undefined))
const loginError = computed(() => (loginInvalid.value || (accountAttempted.value && loginMissing.value) ? t('access.users.loginInvalid') : undefined))
const employeeError = computed(() => (accountAttempted.value && mode.value === 'employee' && employeeBlocked.value ? t('settings.teamUsers.employeeRequired') : undefined))
const roleError = computed(() => (rolesAttempted.value && selectedRoleIds.value.length === 0 ? t('settings.teamUsers.roleRequired') : undefined))

const ACCOUNT_ERROR_FIELDS = new Set(['name', 'login', 'employee_id'])
const ACCOUNT_ERROR_CODES = new Set(['account_exists', 'employee_exists', 'employee_archived', 'employee_contact_required', 'user_already_active'])
const ROLES_ERROR_FIELDS = new Set(['assignments', 'role_id'])
const ROLES_ERROR_CODES = new Set(['role_disabled', 'scope_role_invalid', 'scope_kind_invalid', 'unsupported_scope', 'self_grant_restricted'])

function stepForServerError(error: unknown): UserGrantStep | null {
  if (!(error instanceof ApiError)) return null
  if ((error.field && ACCOUNT_ERROR_FIELDS.has(error.field)) || ACCOUNT_ERROR_CODES.has(error.code)) return 'account'
  if ((error.field && ROLES_ERROR_FIELDS.has(error.field)) || ROLES_ERROR_CODES.has(error.code)) return 'roles'
  return null
}

function jumpToErrorStep(target: UserGrantStep) {
  step.value = target
  modalRef.value?.clearError()
  modalRef.value?.jumpToStep(target, { markAsError: true })
}

function validateStep(target: UserGrantStep): boolean {
  if (target === 'account') {
    accountAttempted.value = true
    return !identityMissing.value && !existingUser.isLoading.value && !existingUser.error.value
  }
  rolesAttempted.value = true
  if (!validateStep('account')) {
    jumpToErrorStep('account')
    return false
  }
  return selectedRoleIds.value.length > 0 && !roles.isLoading.value
}

const steps = computed<ActionStep[]>(() => [
  {
    id: 'account',
    title: t('access.users.accountDetails'),
    icon: 'i-lucide-user-plus',
    validate: () => validateStep('account'),
  },
  {
    id: 'roles',
    title: t('access.users.rolesTitle'),
    icon: 'i-lucide-shield',
    validate: () => validateStep('roles'),
  },
])

// The employee's work email is the suggested login; the administrator may change it before sending.
watch(selectedCandidate, (candidate, previous) => {
  if (mode.value === 'employee' && (login.value === '' || login.value === (previous?.work_email ?? ''))) login.value = candidate?.work_email ?? ''
})
// The roles of a stopped account are preselected, and leave with it when another person is chosen.
watch(existingUser.data, (user, previous) => {
  if (user?.id === previous?.id) return
  const left = new Set(heldRoles(previous?.assignments ?? []).map((role) => role.id))
  const chosen = selectedRoleIds.value.filter((id) => !left.has(id))
  selectedRoleIds.value = chosen.length ? chosen : heldRoles(user?.assignments ?? []).map((role) => role.id)
})

async function submit() {
  errorKey.value = ''
  const companyId = me.value?.company.id
  if (!hydrated.value || !companyId) return
  if (!validateStep('roles')) return
  const selectedEmployeeId = employeeId.value
  const selectedRoleIdsSnapshot = selectedRoleIds.value.slice()
  const reactivating = isReactivation.value
  if (identityMissing.value || selectedRoleIdsSnapshot.length === 0 || !companyId || !hydrated.value) return
  const assignments = selectedRoleIdsSnapshot.map((role_id) => ({ role_id, scope: { kind: 'company' as const, id: companyId } }))
  try {
    let user: Awaited<ReturnType<typeof grant.mutateAsync>>
    if (mode.value === 'account') {
      user = await grant.mutateAsync({ name: name.value, login: login.value.trim(), assignments })
    } else if (reactivating) {
      if (!existingUser.data.value) { errorKey.value = t('access.users.loadingAccount'); return }
      user = await updateAccess.mutateAsync({ id: existingUser.data.value.id, body: { expected_version: existingUser.data.value.version, assignments } })
      user = await reactivate.mutateAsync({ id: user.id, body: { expected_version: user.version } })
    } else if (selectedEmployeeId) {
      user = await grantFromEmployee.mutateAsync({ employee_id: selectedEmployeeId, login: login.value.trim(), assignments })
    } else return
    saved.value = true
    sent.value = { id: user.id, email: user.login, reactivated: reactivating }
  } catch (error) {
    const details = error instanceof ApiError && error.code === 'account_exists' ? ExistingAccountDetailsSchema.safeParse(error.details) : undefined
    if (details?.success) {
      existing.value = { name: details.data.existing_account.name, homeCompany: details.data.existing_account.home_company }
      return
    }
    errorKey.value = accessErrorMessage(error, t)
    const targetStep = stepForServerError(error)
    if (targetStep) jumpToErrorStep(targetStep)
  }
}

function onFormSubmit() {
  if (!hydrated.value || busy.value) return
  if (step.value !== 'roles') {
    modalRef.value?.next()
    return
  }
  return submit()
}

async function confirmMembership() {
  const companyId = me.value?.company.id
  if (!existing.value || !companyId || !hydrated.value || busy.value) return
  membershipError.value = ''
  try {
    const member = await addMembership.mutateAsync({
      login: login.value.trim(),
      assignments: selectedRoleIds.value.map((role_id) => ({ role_id, scope: { kind: 'company' as const, id: companyId } })),
      ...(mode.value === 'employee' && employeeId.value ? { employee_id: employeeId.value } : {}),
    })
    saved.value = true
    existing.value = null
    added.value = { name: member.name }
  } catch (error) {
    membershipError.value = membershipErrorMessage(error, t)
  }
}
function declineMembership() {
  existing.value = null
  membershipError.value = ''
  step.value = 'account'
}
function inviteAnother() {
  name.value = ''
  login.value = ''
  employeeId.value = undefined
  selectedCandidate.value = undefined
  selectedRoleIds.value = []
  accountAttempted.value = false
  rolesAttempted.value = false
  errorKey.value = ''
  saved.value = false
  sent.value = null
  added.value = null
  step.value = 'account'
  modalRef.value?.reset('account')
}
</script>

<template>
  <SharedActionModal
    ref="modalRef"
    v-model:step="modalStep"
    :title="t('access.users.grantTitle')"
    :back-to="backTo"
    :steps="showForm ? steps : undefined"
    :pending="busy"
  >
    <SharedPageState empty-icon="i-lucide-lock" v-if="forbidden" :empty="true" :empty-text="t('access.forbidden')" />
    <div v-else-if="sent" class="liwan-form">
      <UAlert role="status" color="success" variant="subtle" icon="i-lucide-mail-check" :title="t(sent.reactivated ? 'access.users.resetLinkSentTitle' : 'access.users.invitationSentTitle', { email: sent.email })" :description="sent.reactivated ? undefined : t('access.users.invitationSentBody')" />
      <SharedFormActions>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton color="neutral" variant="outline" :label="t('access.users.inviteAnother')" @click="inviteAnother" />
          <UButton :to="{ path: `/settings/team/users/${sent.id}`, query: { returnTo: backTo } }" color="primary" :label="t('access.users.viewUser')" />
        </div>
      </SharedFormActions>
    </div>
    <div v-else-if="added" class="liwan-form">
      <UAlert role="status" color="success" variant="subtle" icon="i-lucide-user-check" :title="t('access.members.addedTitle', { name: added.name })" :description="t('access.members.addedBody')" />
      <SharedFormActions>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton color="neutral" variant="outline" :label="t('access.users.inviteAnother')" @click="inviteAnother" />
          <UButton :to="backTo" color="primary" :label="t('access.members.backToUsers')" />
        </div>
      </SharedFormActions>
    </div>
    <ExistingAccountConfirm v-else-if="existing" :name="existing.name" :home-company="existing.homeCompany" :pending="addMembership.isPending.value" :error="membershipError" @confirm="confirmMembership" @cancel="declineMembership" />
    <UForm v-else :state="{ name, login, employeeId, selectedRoleIds }" class="liwan-form" method="post" novalidate @submit="onFormSubmit">
      <SharedUnsavedChanges :dirty="dirty" />
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="errorKey" data-testid="settings-user-error" />
      <UAlert v-if="atSeatLimit" role="alert" color="warning" variant="subtle" icon="i-lucide-users" :title="t('access.users.seatLimitReached', { limit: seatLimit })" />

      <div v-show="step === 'account'" class="flex flex-col gap-(--liwan-gap-card)" data-testid="settings-user-step-account">
        <SharedSegmentedControl v-if="bridge.available.value" :label="t('access.users.mode')" :items="modeItems" :model-value="mode" @update:model-value="chosenMode = $event as Mode" />
        <SharedFormSection v-if="mode === 'employee'" panel :title="t('access.users.employee')">
          <div class="grid gap-4">
            <EmployeeAccountPicker v-model="employeeId" v-model:candidate="selectedCandidate" :requested-employee-id="hasRequestedEmployee ? requestedEmployeeId : undefined" />
            <p v-if="employeeError" class="text-sm text-error" role="alert" data-testid="settings-user-employee-error">{{ employeeError }}</p>
            <UFormField v-if="selectedCandidate && !isReactivation && !employeeBlocked" :label="t('access.users.loginEmail')" name="login" :help="t('access.users.employeeLoginHint')" :error="loginError" required>
              <UInput id="login" v-model="login" type="email" autocomplete="off" dir="ltr" class="w-full" required :disabled="!hydrated" />
            </UFormField>
          </div>
        </SharedFormSection>
        <SharedFormSection v-else panel :title="t('access.users.accountDetails')">
          <div class="grid gap-4">
            <UFormField :label="t('access.users.name')" :error="nameError" name="name" required>
              <UInput id="name" v-model="name" autocomplete="off" class="w-full" required :disabled="!hydrated" />
            </UFormField>
            <UFormField :label="t('access.users.loginEmail')" name="login" :help="t('access.users.loginHint')" :error="loginError" required>
              <UInput id="login" v-model="login" type="email" autocomplete="off" dir="ltr" class="w-full" required :disabled="!hydrated" />
            </UFormField>
          </div>
        </SharedFormSection>
        <p v-if="existingUser.isLoading.value" class="text-sm text-muted">{{ t('access.users.loadingAccount') }}</p>
        <UAlert v-else-if="existingUser.error.value" color="error" variant="subtle" :title="t('errors.generic')" />
      </div>

      <div v-show="step === 'roles'" class="flex flex-col gap-(--liwan-gap-card)" data-testid="settings-user-step-roles">
        <SharedFormSection panel :title="t('access.users.role')">
          <div class="grid gap-3">
            <RoleCheckboxes v-model="selectedRoleIds" :roles="availableRoles" :legend="t('access.users.role')" :disabled="!hydrated || roles.isLoading.value" />
            <p v-if="roleError" class="text-sm text-error" role="alert" data-testid="settings-user-role-error">{{ roleError }}</p>
            <p v-if="roles.isLoading.value" class="text-sm text-muted">{{ t('access.users.loadingRoles') }}</p>
            <UAlert v-else-if="roles.error.value" color="error" variant="subtle" :title="t('errors.generic')" />
          </div>
        </SharedFormSection>
        <p v-if="!atSeatLimit && seatLimit !== null" class="text-sm text-muted" data-testid="seat-line">{{ t('access.users.seatLine', { number: seatNumber, limit: seatLimit }) }}</p>
        <SharedFormSection v-if="capabilitiesError || selectedCapabilities.length" panel :title="t('access.users.resultingCapabilities')">
          <SharedPageState :error="capabilitiesError" @retry="retryCapabilities">
            <ul class="flex flex-wrap gap-2">
              <li v-for="(capability, index) in selectedCapabilities" :key="index"><SharedStatusBadge tone="neutral" size="sm" :label="capability" /></li>
            </ul>
          </SharedPageState>
        </SharedFormSection>
      </div>

      <SharedFormActions>
        <div class="flex flex-wrap items-center gap-2">
          <UButton
            v-if="step === 'account'"
            :to="backTo"
            color="neutral"
            variant="outline"
            :disabled="!hydrated || busy"
            :label="t('app.cancel')"
            data-testid="settings-user-cancel"
          />
          <template v-else>
            <UButton
              type="button"
              color="neutral"
              variant="outline"
              icon="i-lucide-arrow-left"
              :ui="{ leadingIcon: 'rtl:rotate-180' }"
              :disabled="!hydrated || busy"
              :label="t('states.previous')"
              data-testid="settings-user-prev"
              @click="modalRef?.prev()"
            />
            <UButton
              :to="backTo"
              color="neutral"
              variant="ghost"
              :disabled="!hydrated || busy"
              :label="t('app.cancel')"
              data-testid="settings-user-cancel"
            />
          </template>
        </div>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton
            v-if="step === 'account'"
            type="submit"
            color="primary"
            trailing-icon="i-lucide-arrow-right"
            :ui="{ trailingIcon: 'rtl:rotate-180' }"
            :disabled="!hydrated || busy || existingUser.isLoading.value"
            :label="t('states.next')"
            data-testid="settings-user-next"
          />
          <UButton
            v-else
            type="submit"
            color="primary"
            icon="i-lucide-check"
            :loading="busy"
            :label="isReactivation ? t('access.users.reactivateAccount') : t('access.users.sendInvitation')"
            :disabled="!hydrated || busy || roles.isLoading.value || existingUser.isLoading.value || identityMissing || selectedRoleIds.length === 0"
            data-testid="settings-user-submit"
          />
        </div>
      </SharedFormActions>
    </UForm>
  </SharedActionModal>
</template>

<script setup lang="ts">
import { useAdminRoles } from '@/composables/useAdminRoles'
import { useAdminUsers, useAdminUserSeats, useGrantAdminAccount } from '@/composables/useAdminUsers'
import { accessErrorMessage } from '@/utils/accessErrors'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  navigate: []
}>()

const { t, locale } = useI18n()
const { can } = useAccess()
const { me } = useMe()
const hydrated = useHydrated()

const canReadUsers = computed(() => can('access.users.read'))
const canGrantUsers = computed(() => can('access.users.grant'))
const canReadRoles = computed(() => can('access.roles.read'))

const usersQuery = useAdminUsers({ limit: 20 }, canReadUsers)
const rolesQuery = useAdminRoles({ status: 'active' }, computed(() => canGrantUsers.value && canReadRoles.value))
const seatsQuery = useAdminUserSeats(canGrantUsers)
const grant = useGrantAdminAccount()

const fullName = ref('')
const email = ref('')
const selectedRoleId = ref<number | undefined>(undefined)
const inviteError = ref('')
const invitedEmail = ref('')

const assignableRoles = computed(() => (rolesQuery.data.value?.items ?? [])
  .filter(role => role.active && role.assignable)
  .map(role => ({
    value: role.id,
    key: role.key,
    label: locale.value.startsWith('ar') ? role.name.ar : (role.name.en || role.name.ar),
  })))

// A new colleague starts as an employee; without that role the inviter chooses one.
watch(assignableRoles, (items) => {
  selectedRoleId.value ??= items.find(role => role.key === 'employee')?.value
}, { immediate: true })

const emailInvalid = computed(() => email.value.trim() !== '' && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.value.trim()))
const canSubmitInvite = computed(() => (
  hydrated.value
  && canGrantUsers.value
  && !grant.isPending.value
  && fullName.value.trim().length > 0
  && email.value.trim().length > 0
  && !emailInvalid.value
  && selectedRoleId.value !== undefined
  && Boolean(me.value?.company.id)
))

const seatLimit = computed(() => seatsQuery.data.value?.limit ?? null)
const seatUsed = computed(() => seatsQuery.data.value?.used ?? 0)
const atSeatLimit = computed(() => seatLimit.value !== null && seatUsed.value >= seatLimit.value)

// A protected account is Liwan's own: it is no member of the customer's team.
const users = computed(() => (usersQuery.data.value?.items ?? []).filter(user => !user.protected))
const roleNameOf = (name: { ar: string; en: string | null }) => (
  locale.value.startsWith('ar') ? name.ar : (name.en || name.ar)
)

async function submitInvite() {
  inviteError.value = ''
  invitedEmail.value = ''
  const companyId = me.value?.company.id
  if (!canSubmitInvite.value || !companyId || selectedRoleId.value === undefined) return
  try {
    const created = await grant.mutateAsync({
      name: fullName.value.trim(),
      login: email.value.trim(),
      assignments: [{ role_id: selectedRoleId.value, scope: { kind: 'company', id: companyId } }],
    })
    invitedEmail.value = created.login
    fullName.value = ''
    email.value = ''
  } catch (cause) {
    inviteError.value = accessErrorMessage(cause, t)
  }
}
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-team">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.team.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.team.purpose') }}</p>
    </div>

    <!-- Inline teammate invite form -->
    <form
      v-if="canGrantUsers"
      class="space-y-4 rounded-card border border-default bg-elevated/40 p-4"
      data-testid="setup-team-invite-form"
      @submit.prevent="submitInvite"
    >
      <div class="flex flex-wrap items-center justify-between gap-2">
        <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.team.inviteTitle') }}</h4>
        <span v-if="seatLimit !== null" class="text-xs text-muted tabular-nums" data-testid="setup-team-seats">
          {{ t('setup.team.seatsUsed', { used: seatUsed, limit: seatLimit }) }}
        </span>
      </div>

      <UAlert
        v-if="atSeatLimit"
        color="warning"
        variant="subtle"
        icon="i-lucide-users"
        role="alert"
        :title="t('access.users.seatLimitReached', { limit: seatLimit })"
      />

      <div class="liwan-auto-grid gap-3">
        <UFormField name="name" :label="t('access.users.name')" required>
          <UInput v-model="fullName" autocomplete="off" class="w-full" :disabled="!hydrated || grant.isPending.value" data-testid="setup-team-name" />
        </UFormField>
        <UFormField name="login" :label="t('access.users.loginEmail')" :error="emailInvalid ? t('access.users.loginInvalid') : undefined" required>
          <UInput v-model="email" type="email" dir="ltr" autocomplete="off" class="w-full" :disabled="!hydrated || grant.isPending.value" data-testid="setup-team-email" />
        </UFormField>
        <UFormField name="role" :label="t('access.users.role')" required>
          <USelect
            v-model="selectedRoleId"
            :items="assignableRoles"
            :disabled="!hydrated || grant.isPending.value || rolesQuery.isLoading.value"
            class="w-full"
            data-testid="setup-team-role"
          />
        </UFormField>
      </div>

      <UAlert v-if="inviteError" color="error" variant="subtle" role="alert" icon="i-lucide-circle-alert" :title="inviteError" data-testid="setup-team-error" />
      <UAlert v-else-if="invitedEmail" color="success" variant="subtle" role="status" icon="i-lucide-mail-check" :title="t('setup.team.inviteSent', { email: invitedEmail })" data-testid="setup-team-invited" />

      <div class="flex justify-end">
        <UButton
          type="submit"
          color="primary"
          size="sm"
          icon="i-lucide-user-plus"
          :label="t('access.users.sendInvitation')"
          :loading="grant.isPending.value"
          :disabled="!canSubmitInvite"
          data-testid="setup-team-submit"
        />
      </div>
    </form>

    <!-- Live team user list -->
    <section v-if="canReadUsers" class="space-y-2.5" data-testid="setup-team-list">
      <h4 class="text-sm font-semibold text-highlighted">{{ t('setup.team.currentMembers') }}</h4>
      <SharedPageState :loading="usersQuery.isLoading.value" :error="usersQuery.error.value" @retry="usersQuery.refetch()">
        <ul v-if="users.length" class="divide-y divide-default rounded-card border border-default bg-default">
          <li
            v-for="user in users"
            :key="user.id"
            class="flex items-center justify-between gap-3 px-4 py-2.5"
            data-testid="setup-team-member-row"
          >
            <div class="flex min-w-0 items-center gap-3">
              <SharedPersonAvatar :people="[{ id: user.id, name: user.name }]" />
              <div class="min-w-0">
                <p class="truncate text-sm font-semibold text-highlighted">{{ user.name }}</p>
                <p class="truncate text-xs text-muted" dir="ltr">{{ user.login }}</p>
              </div>
            </div>
            <div class="flex shrink-0 flex-wrap items-center gap-1.5">
              <SharedStatusBadge
                v-if="user.assignments[0]"
                tone="neutral"
                size="sm"
                :label="roleNameOf(user.assignments[0].role.name)"
              />
              <SharedStatusBadge
                :tone="user.invitation ? 'info' : user.active ? 'success' : 'warning'"
                size="sm"
                :label="user.invitation ? t('setup.team.statusPending') : user.active ? t('setup.team.statusActive') : t('setup.team.statusStopped')"
              />
            </div>
          </li>
        </ul>
        <p v-else class="text-sm text-muted">{{ t('setup.team.empty') }}</p>
      </SharedPageState>
    </section>

    <UAlert
      v-else
      color="neutral"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('setup.notes.permission')"
    />

    <div class="flex flex-wrap items-center justify-between gap-2 border-t border-default pt-4">
      <UButton
        v-if="canReadUsers"
        to="/settings/team/users"
        color="neutral"
        variant="ghost"
        size="sm"
        icon="i-lucide-external-link"
        :label="t('setup.steps.team.action')"
        @click="emit('navigate')"
      />
      <span v-else />
      <div class="flex flex-wrap items-center gap-2">
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          :label="t('setup.actions.skip')"
          :disabled="!hydrated || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-team-skip"
          @click="emit('skip')"
        />
        <UButton
          type="button"
          color="primary"
          :label="t('setup.actions.continue')"
          :loading="props.busy"
          :disabled="!hydrated || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-team-done"
          @click="emit('done')"
        />
      </div>
    </div>
  </div>
</template>

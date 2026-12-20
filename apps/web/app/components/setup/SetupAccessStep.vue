<script setup lang="ts">
import { useAdminRoles } from '@/composables/useAdminRoles'

const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  navigate: []
}>()

const { t, locale } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const canReadRoles = computed(() => can('access.roles.read'))

const { data: rolesData, isLoading, error, refetch } = useAdminRoles({ status: 'active' }, canReadRoles)
const roles = computed(() => rolesData.value?.items ?? [])

const roleTitle = (role: { name: { ar: string; en: string | null } }) => (
  locale.value.startsWith('ar') ? role.name.ar : (role.name.en || role.name.ar)
)
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-access">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.access.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.access.purpose') }}</p>
    </div>

    <UAlert
      v-if="!canReadRoles"
      color="neutral"
      variant="subtle"
      icon="i-lucide-lock"
      :title="t('setup.notes.permission')"
      data-testid="setup-access-no-permission"
    />

    <SharedPageState v-else :loading="isLoading" :error="error" @retry="refetch()">
      <div v-if="roles.length" class="divide-y divide-default rounded-card border border-default bg-default" data-testid="setup-access-roles">
        <div
          v-for="role in roles"
          :key="role.id"
          class="flex items-start justify-between gap-3 px-4 py-3"
          data-testid="setup-access-role-row"
        >
          <div class="min-w-0 space-y-0.5">
            <div class="flex flex-wrap items-center gap-2">
              <p class="text-sm font-semibold text-highlighted">{{ roleTitle(role) }}</p>
              <SharedStatusBadge
                :tone="role.protected ? 'primary' : 'neutral'"
                size="sm"
                :label="role.type === 'built_in' ? t('setup.access.builtIn') : t('setup.access.custom')"
              />
            </div>
            <p v-if="role.description" class="text-xs text-muted">{{ role.description }}</p>
          </div>
          <span class="shrink-0 text-xs font-medium text-muted tabular-nums">
            {{ t('setup.access.memberCount', { count: role.user_count }, role.user_count) }}
          </span>
        </div>
      </div>
      <p v-else class="text-sm text-muted">{{ t('setup.access.empty') }}</p>
    </SharedPageState>

    <div class="flex flex-wrap items-center justify-between gap-2 border-t border-default pt-4">
      <UButton
        v-if="canReadRoles"
        to="/settings/team/roles"
        color="neutral"
        variant="ghost"
        size="sm"
        icon="i-lucide-external-link"
        :label="t('setup.access.manageRoles')"
        data-testid="setup-access-manage-roles"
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
          data-testid="setup-access-skip"
          @click="emit('skip')"
        />
        <UButton
          type="button"
          color="primary"
          :label="t('setup.actions.continue')"
          :loading="props.busy"
          :disabled="!hydrated || props.busy"
          class="pointer-coarse:min-h-11"
          data-testid="setup-access-done"
          @click="emit('done')"
        />
      </div>
    </div>
  </div>
</template>

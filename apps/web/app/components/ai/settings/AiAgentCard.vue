<script setup lang="ts">
import type { AiAgentSetting, AiAgentSettings, AiToolMode, RoleSummary } from '@liwan/contracts'
import { useSaveAiAgent } from '@/composables/ai/useAiSettings'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { useAdminRoleDetails } from '@/composables/useAdminRoles'

// One specialist agent as the administrator narrows it (spec 2026-11-04 §6.7): on or off, read only, limited to some
// roles, and each tool on, waiting for the user's approval, or off. None of it can give an employee more than their own
// permissions; the server enforces every choice. `roles` is null for a manager who cannot read the role catalog. A save
// carries the revision it was read at; another administrator's save first answers 409 and the card locks until reloaded.
const props = defineProps<{ agent: AiAgentSetting; roles: RoleSummary[] | null; reloadAgents: () => Promise<AiAgentSettings> }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const canWrite = computed(() => can('ai.settings.manage'))
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const toast = useToast()
const { mutateAsync: saveAgent } = useSaveAiAgent()

type Draft = { enabled: boolean; read_only: boolean; memory: boolean; role_ids: number[]; tools: Record<string, AiToolMode> }
const read = (agent: AiAgentSetting): Draft => ({
  enabled: agent.enabled, read_only: agent.read_only, memory: agent.memory, role_ids: [...agent.role_ids],
  tools: Object.fromEntries(agent.tools.map(tool => [tool.name, tool.mode])),
})
const current = (agents: AiAgentSettings) => agents.items.find(item => item.key === props.agent.key) ?? props.agent
const editable = computed(() => canWrite.value && !(supportLocked.value && props.agent.memory_fixed))
const { draft, state, save, revert, reload } = useSettingsForm<AiAgentSetting, Draft>({
  source: () => props.agent,
  read,
  save: async (values, latest) => {
    // A locked save sends the memory alone: the server judges every tool and role again.
    // Agents with fixed memory (such as `ai_help`) reject `memory` in PATCH payloads, so omit it whenever
    // `memory_fixed` is true (and return early if support-locked leaves no editable fields).
    // Roles are sent only when changed: a manager without the role catalog, or an agent kept on a role archived since,
    // still saves its other choices.
    if (!editable.value) return latest
    const { role_ids: roleIds, memory, ...withoutRolesAndMemory } = values
    const rolesChanged = JSON.stringify([...roleIds].sort()) !== JSON.stringify([...props.agent.role_ids].sort())
    const base = props.agent.memory_fixed ? withoutRolesAndMemory : { ...withoutRolesAndMemory, memory }
    const changes = supportLocked.value ? { memory } : (props.roles !== null && rolesChanged ? { ...base, role_ids: roleIds } : base)
    const saved = await saveAgent({ key: props.agent.key, patch: { ...changes, revision: latest.revision } })
    toast.add({ title: t('ai.settings.saved'), color: 'success' })
    return current(saved)
  },
  reload: async () => current(await props.reloadAgents()),
})
const locked = computed(() => !canWrite.value || !hydrated.value || state.value.saving || state.value.reloading)
// Everything but the memory decides who the agent serves and what waits for an approval.
const approvalLocked = computed(() => locked.value || supportLocked.value)
const text = (value: { ar: string; en: string }) => (locale.value === 'en' ? value.en : value.ar)
const modes = computed(() => (['on', 'approval', 'off'] as const).map(value => ({ value, label: t(`ai.settings.agents.mode.${value}`) })))
const roleName = (role: { name: { ar: string; en: string | null } }) => (locale.value === 'en' ? (role.name.en ?? role.name.ar) : role.name.ar)
const offeredRoles = computed(() => (props.roles ?? []).filter(role => role.assignable && role.active))
// The agent may be limited to roles the catalog no longer offers (disabled, or of a closed application). They stay in the
// list by name, so a limited agent never reads as open to everyone and each can be taken away.
const heldRoleIds = computed(() => props.roles?.length ? props.agent.role_ids.filter(id => !offeredRoles.value.some(role => role.id === id)) : [])
const heldRoles = useAdminRoleDetails(heldRoleIds)
const roleItems = computed(() => [
  ...offeredRoles.value.map(role => ({ value: role.id, label: roleName(role) })),
  ...heldRoleIds.value.map((id) => {
    const role = heldRoles.data.value?.find(item => item.id === id)
    return { value: id, label: role ? roleName(role) : t('access.roles.unlistedRole') }
  }),
])
// A read-only agent keeps its read tools only; its write and draft tools are shown as off.
const toolDisabled = (kind: string) => approvalLocked.value || !draft.value.enabled || (draft.value.read_only && kind !== 'read')
</script>

<template>
  <SharedSettingsCard :id="`agent-${agent.key}`" v-bind="state" :title="text(agent.name)" :description="text(agent.description)" :can-edit="editable" :data-testid="`ai-agent-${agent.key}`" @save="save" @revert="revert" @reload="reload">
    <SharedSettingRow :label="t('ai.settings.agents.enabled')" :name="`${agent.key}-enabled`" :disabled-reason="supportReason">
      <USwitch v-model="draft.enabled" :disabled="approvalLocked" :aria-label="t('ai.settings.agents.enabled')" />
    </SharedSettingRow>
    <SharedSettingRow :label="t('ai.settings.agents.readOnly')" :name="`${agent.key}-read-only`" :description="t('ai.settings.agents.readOnlyHint')">
      <USwitch v-model="draft.read_only" :disabled="approvalLocked || !draft.enabled" :aria-label="t('ai.settings.agents.readOnly')" />
    </SharedSettingRow>
    <UFormField v-if="!agent.memory_fixed" orientation="horizontal" :label="t('ai.settings.agents.memory')" :name="`${agent.key}-memory`" :description="t('ai.settings.agents.memoryHint')">
      <USwitch v-model="draft.memory" :disabled="locked || !draft.enabled" :aria-label="t('ai.settings.agents.memory')" />
    </UFormField>
    <div v-if="roles !== null" class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
      <UFormField :label="t('ai.settings.agents.roles')" :name="`${agent.key}-roles`" :help="t('ai.settings.agents.rolesHint')">
        <USelectMenu v-model="draft.role_ids" multiple value-key="value" class="w-full" :items="roleItems" :disabled="approvalLocked || !draft.enabled" :placeholder="t('ai.settings.agents.allRoles')" :aria-label="t('ai.settings.agents.roles')" />
      </UFormField>
    </div>
    <div class="grid gap-3" role="group" :aria-label="t('ai.settings.agents.tools')">
      <h3 class="text-sm font-medium">{{ t('ai.settings.agents.tools') }}</h3>
      <div class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
        <UFormField v-for="tool in agent.tools" :key="tool.name" :label="text(tool.description)" :name="tool.name" :help="t(`ai.settings.agents.kind.${tool.kind}`)">
          <USelect v-model="draft.tools[tool.name]" class="w-full" :items="modes" :disabled="toolDisabled(tool.kind)" :aria-label="text(tool.description)" />
        </UFormField>
      </div>
    </div>
  </SharedSettingsCard>
</template>

<script setup lang="ts">
import { refDebounced } from '@vueuse/core'
import { useInboxTeamOpen, useInboxTeamWritable } from '@/composables/inbox/inboxFeatures'
import { INBOX_AGENT_STATUS_TONE, inboxAgentStatus } from '@/composables/inbox/inboxAgents'
import { useInboxAgents, useSetInboxAgentAvailability } from '@/composables/inbox/useInbox'

// The inbox agents with their availability. Automatic distribution skips an agent who is unavailable, or outside
// their shift when shifts are on. A holder of the assign capability switches anyone; an agent switches only themselves.
// The weekly shifts are edited with the teams, on the auto-reply board. While the team module is not writable nobody
// switches anyone, so only the list is drawn.
const SEARCH_DEBOUNCE_MS = 300
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { me } = useMe()
const { can } = useAccess()
const search = ref('')
// The server narrows the list by name once typing pauses; clearing the box restores every agent.
const term = refDebounced(search, SEARCH_DEBOUNCE_MS)
const { data, isLoading, error, refetch } = useInboxAgents(true, term)
const searching = computed(() => term.value.trim().length > 0)
const { mutate: setAvailability, isPending } = useSetInboxAgentAvailability()
const teamWritable = useInboxTeamWritable()
const teamsOpen = useInboxTeamOpen()
const items = computed(() => data.value?.items ?? [])
const canAssign = computed(() => can('inbox.conversations.assign'))
const canToggle = (id: number) => teamWritable.value && (canAssign.value || (can('inbox.conversations.reply') && id === me.value?.id))

function toggle(userId: number, available: boolean) {
  if (!hydrated.value || isPending.value) return
  setAvailability({ userId, available }, {
    onError: e => toast.add({ title: e instanceof Error ? e.message : t('errors.generic'), color: 'error' }),
  })
}
</script>

<template>
  <SharedRecordSection id="agents" variant="panel" class="liwan-settings-anchor" :title="t('inbox.settings.agents.title')" :description="t(teamsOpen ? 'inbox.settings.agents.hint' : 'inbox.settings.agents.hintNoTeams')">
    <UInput
      v-model="search"
      class="mb-3 w-full"
      icon="i-lucide-search"
      :placeholder="t('inbox.settings.agents.search')"
      :aria-label="t('inbox.settings.agents.search')"
      :disabled="!hydrated"
      data-testid="inbox-agents-search"
    />
    <SharedLoadingSkeleton v-if="isLoading" />
    <SharedPageState v-else-if="error" :error="error" @retry="refetch()" />
    <p v-else-if="!items.length" class="text-sm text-muted" data-testid="inbox-agents-empty">{{ searching ? t('inbox.settings.agents.noMatch') : t('inbox.settings.agents.empty') }}</p>
    <ul v-else class="flex flex-col divide-y divide-default" data-testid="inbox-agents">
      <li v-for="agent in items" :key="agent.id" class="flex flex-wrap items-center gap-3 py-3" :data-testid="`inbox-agent-${agent.id}`">
        <span class="min-w-0 flex-1 truncate font-medium text-highlighted">{{ agent.name }}</span>
        <SharedStatusBadge :tone="INBOX_AGENT_STATUS_TONE[inboxAgentStatus(agent)]" :label="t(`inbox.agentStatus.${inboxAgentStatus(agent)}`)" />
        <USwitch :model-value="agent.available" :disabled="!hydrated || isPending || !canToggle(agent.id)" :aria-label="t('inbox.settings.agents.available', { name: agent.name })" @update:model-value="toggle(agent.id, $event)" />
      </li>
    </ul>
  </SharedRecordSection>
</template>

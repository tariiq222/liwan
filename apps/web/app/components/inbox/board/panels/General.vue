<script setup lang="ts">
import InboxBoardPanelFrame from '@/components/inbox/board/InboxBoardPanelFrame.vue'
import { NEW_TEAM_STOP, inboxModuleOpen, readsTeamMembers, teamStop, type InboxBoardChannel } from '@/composables/inbox/inboxBoardNodes'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxDepartments } from '@/composables/inbox/useInboxSettings'
import { joinList } from '@/utils/listFormat'

// Where a conversation that no rule moved is, and the company's teams, each of which opens its own settings. It holds no
// field of its own.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ channel: InboxBoardChannel | null; readonly: boolean }>()
const emit = defineEmits<{ close: []; select: [stop: string] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const gate = useInboxBoardGate()
const teamsOpen = computed(() => inboxModuleOpen(gate.features, 'inbox.team'))
const teams = useInboxDepartments(teamsOpen)
const items = computed(() => teams.data.value?.items ?? [])
const showsMembers = computed(() => readsTeamMembers(gate))

/** Known only with teams on, from a channel list that says it. */
const landing = computed(() => (teamsOpen.value && props.channel?.department !== undefined ? props.channel : null))
const landingText = computed(() => {
  if (!landing.value) return t('inboxBoard.units.general.condition')
  const { name, department } = landing.value
  return department ? t('inboxBoard.general.landsTeam', { channel: name, team: department.name }) : t('inboxBoard.general.landsGeneral', { channel: name })
})
const membersText = (members: { name: string }[]) => (members.length ? joinList(members.map(({ name }) => name), t) : t('inboxBoard.team.noMembers'))
</script>

<template>
  <InboxBoardPanelFrame :title="t('inboxBoard.units.general.title')" readonly @close="emit('close')">
    <div class="flex flex-col items-start gap-1">
      <p class="text-sm text-muted">{{ landingText }}</p>
      <UButton v-if="landing && gate.can('inbox.channels.manage')" type="button" color="neutral" variant="link" size="sm" class="p-0 underline" :disabled="!hydrated" :label="t('inboxBoard.general.openStart')" data-testid="inbox-board-landing-change" @click="emit('select', 'start')" />
    </div>
    <section v-if="teamsOpen" class="flex flex-col gap-2" :aria-label="t('inboxBoard.general.teams')">
      <div class="flex items-center justify-between gap-3">
        <h3 class="text-sm font-medium text-highlighted">{{ t('inboxBoard.general.teams') }}</h3>
        <UButton v-if="!props.readonly" type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-plus" :disabled="!hydrated" :label="t('inboxBoard.general.addTeam')" data-testid="inbox-board-team-add" @click="emit('select', NEW_TEAM_STOP)" />
      </div>
      <p v-if="!items.length" class="text-sm text-muted">{{ t('inboxBoard.general.noTeams') }}</p>
      <ul v-else class="flex flex-col divide-y divide-default">
        <li v-for="team in items" :key="team.id" class="py-1">
          <UButton type="button" color="neutral" variant="ghost" block class="justify-between text-start" trailing-icon="i-lucide-chevron-right" :ui="{ trailingIcon: 'rtl:rotate-180' }" :disabled="!hydrated" :data-testid="`inbox-board-team-${team.id}`" @click="emit('select', teamStop(team.id))">
            <span class="flex min-w-0 flex-col gap-0.5">
              <span class="wrap-anywhere">{{ team.name }}</span>
              <span v-if="showsMembers" class="line-clamp-2 text-xs font-normal text-muted">{{ membersText(team.members) }}</span>
              <span v-if="team.assignment_policy" class="text-xs font-normal text-muted">{{ t('inboxBoard.team.policy') }}: {{ t(`inboxBoard.distribution.assignment.${team.assignment_policy}`) }}</span>
            </span>
          </UButton>
        </li>
      </ul>
    </section>
  </InboxBoardPanelFrame>
</template>

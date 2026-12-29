<script setup lang="ts">
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import InboxBoardTeamCard from '@/components/inbox/board/InboxBoardTeamCard.vue'
import { ruleCondition, ruleReplyPreview } from '@/composables/inbox/inboxAutomation'
import { RULE_PARTS, inboxModuleOpen, ruleIdOfUnit, teamStop, type InboxBoardUnit } from '@/composables/inbox/inboxBoardNodes'
import { useInboxFlowsEnabled } from '@/composables/inbox/inboxFeatures'
import { useInboxRules } from '@/composables/inbox/useInboxAutomation'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxFlow } from '@/composables/inbox/useInboxFlows'
import { useInboxDepartments } from '@/composables/inbox/useInboxSettings'

// A rule group: when it runs, what it does and what comes after, each one opening its tab in the panel, and the team it
// moves the conversation to in its corner. A rule that is not saved yet is its title alone.
defineOptions({ inheritAttrs: false })
const props = defineProps<{ unit: InboxBoardUnit; stop: (id: string) => Record<string, unknown>; open: (id: string) => void }>()
const { t } = useI18n()
const rules = useInboxRules()
const rule = computed(() => rules.data.value?.items.find(({ id }) => id === ruleIdOfUnit(props.unit.id)))

const flowsOn = useInboxFlowsEnabled()
// Only a rule that asks for one answer needs its form, for the names of the field and the answer.
const flow = useInboxFlow(() => (flowsOn.value && rule.value?.flow_field_key ? rule.value.flow?.id ?? null : null))
const condition = computed(() => rule.value && ruleCondition(rule.value, t, flow.data.value))

const { features } = useInboxBoardGate()
const showsTeam = computed(() => inboxModuleOpen(features, 'inbox.team'))
const teams = useInboxDepartments(showsTeam)
/** The rule's team as listed; a team of another company is not, and has no settings here. */
const listedTeam = computed(() => teams.data.value?.items.find(({ id }) => id === rule.value?.department?.id))

const reply = computed(() => (rule.value?.reply ? ruleReplyPreview(rule.value.reply) : null))
const actions = computed(() => {
  if (!rule.value) return []
  const { department, assignee, tags, priority, resolve } = rule.value
  return [
    reply.value && t(`inboxBoard.rule.reply.${reply.value.kind}`),
    // The corner names it already.
    department && !showsTeam.value && t('inboxBoard.rule.actions.team', { name: department.name }),
    assignee && t('inboxBoard.rule.actions.assignee', { name: assignee.name }),
    ...tags.map(({ name }) => t('inboxBoard.rule.actions.tag', { name })),
    priority && t('inboxBoard.rule.actions.priority', { name: t(`inbox.priorities.${priority}`) }),
    resolve && t('inbox.automation.rules.resolveAction'),
  ].filter(action => action !== null && action !== false)
})

const partStop = (part: typeof RULE_PARTS[number]) => `${props.unit.id}.${part}`
const openTeam = () => props.open(listedTeam.value ? teamStop(listedTeam.value.id) : partStop('then'))
</script>

<template>
  <InboxBoardNodeTitle v-if="!rule" :unit="props.unit" :stop="props.stop" />
  <div v-else class="flex w-72 flex-col gap-3 md:w-auto" :data-testid="`inbox-board-${props.unit.id}`">
    <div class="flex flex-wrap items-center gap-2">
      <p class="min-w-0 max-w-80 text-sm font-semibold wrap-anywhere text-highlighted">{{ rule.name }}</p>
      <UBadge v-if="!rule.active" color="neutral" variant="subtle" size="sm" :label="t('inboxBoard.rule.paused')" />
      <InboxBoardTeamCard v-if="showsTeam" class="ms-auto" :team="rule.department" :listed="listedTeam" :data-testid="`inbox-board-${props.unit.id}-team`" @click="openTeam" />
    </div>
    <div class="flex flex-col gap-2 md:flex-row">
      <div v-for="part in RULE_PARTS" v-bind="props.stop(partStop(part))" :key="part" class="flex min-w-0 flex-col gap-1.5 rounded-control border border-default p-3 md:w-52" :data-testid="`inbox-board-${partStop(part)}`">
        <p class="text-xs font-medium text-muted">{{ t(`inboxBoard.rule.parts.${part}`) }}</p>
        <template v-if="part === 'when'">
          <p class="line-clamp-4 text-sm wrap-anywhere text-highlighted">{{ condition }}</p>
          <p class="text-xs text-muted">{{ t(`inbox.automation.rules.hours.${rule.hours}`) }}</p>
        </template>
        <template v-else-if="part === 'then'">
          <p v-if="reply?.text" class="line-clamp-2 text-sm wrap-anywhere text-highlighted">{{ reply.text }}</p>
          <ul class="flex flex-wrap gap-1">
            <li v-for="action in actions" :key="action" class="max-w-full rounded-inner bg-elevated px-1.5 py-0.5 text-xs wrap-anywhere text-toned">{{ action }}</li>
          </ul>
        </template>
        <p v-else class="text-sm text-highlighted">{{ t(rule.stop ? 'inboxBoard.rule.stops' : 'inboxBoard.rule.continues') }}</p>
      </div>
    </div>
  </div>
</template>

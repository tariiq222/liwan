<script setup lang="ts">
import type { InboxRuleTestResult } from '@liwan/contracts'
import type { LocationQueryRaw, RouteLocationNormalized } from 'vue-router'
import type { FlowBoardPoint } from '@liwan/ui/app/utils/flowBoard'
import InboxBoardNodeTitle from '@/components/inbox/board/InboxBoardNodeTitle.vue'
import InboxBoardTester from '@/components/inbox/board/InboxBoardTester.vue'
import { boardContent, boardPanel } from '@/components/inbox/board/boardParts'
import {
  CHANNEL_STOPS, DRAFT_STOP, boardEdges, boardUnits, draftAfterOf, draftOfStop, inboxModuleOpen, panelOfStop, parseNodeQuery, ruleIdOfUnit, teamStop, unitOfStop, type InboxBoardContext,
} from '@/composables/inbox/inboxBoardNodes'
import { connectOrder } from '@/composables/inbox/inboxBoardOrder'
import { testHighlights } from '@/composables/inbox/inboxBoardTest'
import { CHANNEL_KIND_ICON } from '@/composables/inbox/inboxChannelKind'
import { useInboxRules, useReorderInboxRules } from '@/composables/inbox/useInboxAutomation'
import { useInboxBoardChannels } from '@/composables/inbox/useInboxBoardChannels'
import { useInboxBoardGate } from '@/composables/inbox/useInboxBoardGate'
import { useInboxBoardLayout } from '@/composables/inbox/useInboxBoardLayout'
import { useInboxTeams } from '@/composables/inbox/useInboxSettings'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'
import { firstQuery } from '@/utils/routeQuery'
import { parsePositiveId } from '@/utils/routeParams'

/*
 * What happens to an incoming message, as one board: which steps it has is `inboxBoardNodes`, what each one shows and edits
 * is its content and panel file (`boardParts`). The address holds the picked channel and the open step (`?channel=`,
 * `?node=`, `?after=` for a new rule), so a link, a refresh and Back all work. `?member=` asks for a person's hours: the
 * step that lists them opens, and the list opens them.
 *
 * Dragging a step and dropping a connection write at once. A panel holds one draft; anything that would drop it asks first.
 */
const { t } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const route = useRoute()
const router = useRouter()
const { me } = useMe()
const { can: canReach } = useAccess()

const gate = useInboxBoardGate()
const { features, can } = gate
/** Why this account may not change who sees a conversation. Read here and not in the panels: a route loads only the messages its static imports ask for. */
const { reason: supportReason } = useApprovalSettingsLock()
const say = (title: string) => (error: unknown) => {
  toast.add({ title, description: error instanceof Error ? error.message : t('errors.generic'), color: 'error' })
}

/* What the board is drawn from. */
const readsRules = computed(() => can('inbox.automation.manage') && inboxModuleOpen(features, 'inbox.automation'))
const readsTeams = computed(() => inboxModuleOpen(features, 'inbox.team'))
const channels = useInboxBoardChannels(gate)
const rules = useInboxRules(readsRules)
const teams = useInboxTeams(readsTeams)
const layout = useInboxBoardLayout(say(t('inboxBoard.moveFailed')))
const { mutate: reorder, isPending: reordering } = useReorderInboxRules()

const sources = computed(() => [
  { ready: channels.data.value !== undefined, error: channels.error.value, refetch: channels.refetch },
  { ready: !readsRules.value || rules.data.value !== undefined, error: rules.error.value, refetch: rules.refetch },
  { ready: !readsTeams.value || teams.data.value !== undefined, error: teams.error.value, refetch: teams.refetch },
  { ready: layout.ready.value, error: layout.error.value, refetch: layout.refetch },
])
const missing = computed(() => sources.value.filter(source => !source.ready))
const ready = computed(() => missing.value.length === 0)
const failure = computed(() => missing.value.find(source => source.error)?.error)
const retry = () => { for (const source of missing.value) void source.refetch() }

const channelItems = computed(() => (channels.data.value ?? []).map(({ id, name, kind }) => ({ value: id, label: name, icon: CHANNEL_KIND_ICON[kind] })))
const channelOf = (id: number | null) => channels.data.value?.find(offered => offered.id === id)
/** The channel of an address that names none: the first one offered, kept while it is offered, whatever comes before it later. */
const firstChannel = ref<number | null>(null)
watch(() => channelOf(firstChannel.value)?.id ?? channels.data.value?.[0]?.id ?? null, (id) => { firstChannel.value = id }, { immediate: true, flush: 'sync' })
const channel = computed(() => channelOf(parsePositiveId(route.query.channel)) ?? channelOf(firstChannel.value) ?? null)
const context = computed<InboxBoardContext>(() => ({
  ...gate, t,
  channel: channel.value,
  teams: teams.data.value?.items ?? [],
  rules: rules.data.value?.items ?? [],
  demo: me.value?.platform?.is_demo === true,
  draftAfter: draftAfterOf(route.query),
}))
const units = computed(() => boardUnits(context.value))
const edges = computed(() => boardEdges(units.value, context.value))
const readonly = computed(() => !features('inbox.enabled', true))

/* The open step. */
const opened = computed(() => parseNodeQuery(route.query, units.value))
/** Whether the address names no channel, or the one shown; a named channel the board does not offer is replaced by another. */
const knownChannel = computed(() => route.query.channel === undefined || firstQuery(route.query.channel) === String(channel.value?.id))
const stop = computed(() => (!knownChannel.value && CHANNEL_STOPS.includes(opened.value.stop ?? '') ? null : opened.value.stop))
const selectedUnit = computed(() => (stop.value === null ? undefined : units.value.find(({ id }) => id === unitOfStop(stop.value!))))

/** The address with other `node`, `after` or `channel` values; one left out goes, and a named member goes with the step. */
function queryWith(changes: LocationQueryRaw): LocationQueryRaw {
  const { node: _node, after: _after, member: _member, ...rest } = route.query
  return { ...rest, ...changes }
}
const selected = computed({
  get: () => stop.value,
  set: (next) => {
    // A step the user may not read is on the board and opens nothing.
    if (next !== null && !units.value.some(unit => unit.stops.includes(next))) return
    void router.push({ query: queryWith(next === null ? {} : { node: next }) })
  },
})

/* The panel's draft. */
const guard = useTemplateRef<{ confirmDiscard: () => Promise<boolean> }>('guard')
const dirty = ref(false)
const dropped = ref(0)
const draft = computed(() => (stop.value === null ? null : draftOfStop(stop.value)))
/** A new key is a new panel with the saved values. */
const panelKey = computed(() => [draft.value, channel.value?.id, dropped.value].join(':'))
const panel = computed(() => (selectedUnit.value ? boardPanel(panelOfStop(stop.value!, selectedUnit.value)) : undefined))

/** Whether a change of the address keeps the open draft. A part that is not on the board opens nothing, so it keeps none. */
const sameDraft = (to: RouteLocationNormalized, from: RouteLocationNormalized) => {
  const [next, current] = [firstQuery(to.query.node), firstQuery(from.query.node)]
  if (next !== undefined && !units.value.some(unit => unit.stops.includes(next))) return false
  return draftOfStop(next ?? '') === draftOfStop(current ?? '') && firstQuery(to.query.channel) === firstQuery(from.query.channel)
}

/** Asks before a change that would drop the draft, and drops it when the reader agrees. */
async function dropDraft(): Promise<boolean> {
  if (!await guard.value!.confirmDiscard()) return false
  if (dirty.value) {
    dirty.value = false
    dropped.value += 1
    // The route guard reads the draft state too, and must not ask again.
    await nextTick()
  }
  return true
}

async function closePanel(close: () => void) {
  // A panel that saved and closes in one go has just said that it is clean.
  await nextTick()
  close()
}

/** A saved draft has its own step now, on the board of the channel it was given; no address of the draft is left behind. */
async function showSaved(next: string, channelId: number | null) {
  await nextTick()
  await router.replace({ query: { ...queryWith({ node: next }), ...(channelId === null || channelId === channel.value?.id ? {} : { channel: String(channelId) }) } })
}

/* A link to a step, a channel or a place that is not on this board: cleaned without a trace in the history. */
const knownPlace = computed(() => route.query.after === undefined || opened.value.after !== null)
const stale = computed(() => hydrated.value && ready.value && (!knownChannel.value || !knownPlace.value || (route.query.node !== undefined && stop.value === null)))
watch([panelKey, () => route.fullPath], ([key, path], [previousKey, previousPath]) => {
  if (key === previousKey) return
  // The reader moves by the address, and the guard asked on the way; under the same address somebody else took the step away.
  if (dirty.value && path === previousPath) toast.add({ title: t('inboxBoard.stepGone'), color: 'warning' })
  dirty.value = false
})
watch(stale, async (isStale) => {
  if (!isStale) return
  await nextTick()
  const { node, after, channel: wanted, ...rest } = route.query
  await router.replace({ query: { ...rest, ...(knownChannel.value ? { channel: wanted } : {}), ...(stop.value === null ? {} : { node }), ...(knownPlace.value ? { after } : {}) } })
}, { immediate: true })

/* A link to a person's hours names no step: the one of their first team opens, else distribution. */
const unplaced = computed(() => hydrated.value && ready.value && !stale.value && route.query.member !== undefined && route.query.node === undefined)
watch(unplaced, async (isUnplaced) => {
  if (!isUnplaced) return
  await nextTick()
  const userId = parsePositiveId(route.query.member)
  // The list itself: the board's context keeps no members.
  const team = teams.data.value?.items.find(({ members }) => members.some(({ id }) => id === userId))
  const next = team ? teamStop(team.id) : 'distribution'
  // Without the team module no step lists people, the distribution of the shared box included.
  const offered = userId !== null && readsTeams.value && units.value.some(unit => unit.stops.includes(next))
  await router.replace({ query: offered ? { ...route.query, node: next } : queryWith({}) })
}, { immediate: true })

/* Changes made on the drawing. */
async function move(unitId: string, point: FlowBoardPoint) {
  if (await dropDraft()) layout.move(unitId, point)
}

const board = useTemplateRef<{ start: () => void }>('board')
async function arrange() {
  if (!await dropDraft()) return
  const start = () => board.value?.start()
  // The new places have to be drawn first; without a stored one they are already.
  if (Object.keys(layout.positions.value).length) watch(layout.positions, start, { once: true })
  else start()
  layout.arrange()
}

async function connect(from: string, to: string) {
  if (reordering.value) return
  // Every rule the server lists, the ones the board hides included: it takes the whole order.
  const next = () => connectOrder(context.value.rules.map(({ id }) => id), ruleIdOfUnit(from) ?? 'hours', ruleIdOfUnit(to) ?? 'distribution')
  if (!next() || !await dropDraft()) return
  const order = next()
  // A refusal means that somebody else changed the rules; the mutation reads them again either way.
  if (order) reorder(order, { onError: say(t('inboxBoard.reorderFailed')) })
}

function addRule({ from }: { from: string }) {
  void router.push({ query: queryWith({ node: DRAFT_STOP, after: ruleIdOfUnit(from) ?? undefined }) })
}

/* Trying a message: the steps it passes stay lit until the rules change or the reader is done. */
const tried = ref<InboxRuleTestResult | null>(null)
const tester = computed(() => readsRules.value && canReach('inbox.automation.manage'))
const highlighted = computed(() => tried.value && testHighlights(tried.value, context.value.rules, readsTeams.value))
watch(() => rules.data.value, () => { tried.value = null })

async function pickChannel(id: number) {
  if (id === channel.value?.id || !await dropDraft()) return
  await router.replace({ query: { ...route.query, channel: String(id) } })
}
</script>

<template>
  <SharedPageState v-if="!ready" :loading="!failure" :error="failure" @retry="retry" />
  <div v-else data-testid="inbox-board">
    <SharedUnsavedChanges ref="guard" :dirty="dirty" guard-route-updates :same-draft="sameDraft" />
    <SharedFlowBoard
      ref="board"
      v-model:selected="selected"
      :nodes="units"
      :edges="edges"
      :positions="layout.positions.value"
      :label="t('inboxBoard.label')"
      :readonly="readonly"
      :highlighted="highlighted"
      @move="move"
      @connect="connect"
      @add="addRule"
      @arrange="arrange"
    >
      <template #toolbar>
        <UFormField v-if="channel" :label="t('inboxBoard.channel')" class="max-w-xs">
          <USelect :model-value="channel.id" :items="channelItems" class="w-full" :disabled="!hydrated" data-testid="inbox-board-channel" @update:model-value="pickChannel" />
        </UFormField>
        <p v-else class="text-sm text-muted">{{ t('inboxBoard.noChannel') }}</p>
      </template>
      <template #node="{ node, highlighted: nodeLit, stop: bindStop, open }">
        <component
          :is="boardContent(node.component)"
          v-if="node.state !== 'locked' && boardContent(node.component)"
          :unit="node"
          :channel="channel"
          :channel-id="channel?.id ?? null"
          :highlighted="nodeLit"
          :lit="highlighted ?? []"
          :stop="bindStop"
          :open="open"
        />
        <InboxBoardNodeTitle v-else :unit="node" :stop="bindStop" />
      </template>
      <template #panel="{ close }">
        <template v-if="selectedUnit && stop">
          <component
            :is="panel"
            :key="panelKey"
            :stop="stop"
            :channel="channel"
            :channel-id="channel?.id ?? null"
            :support-reason="supportReason"
            :readonly="selectedUnit.state === 'readonly'"
            @update:dirty="dirty = $event"
            @close="closePanel(close)"
            @select="selected = $event"
            @saved="showSaved"
          />
        </template>
      </template>
      <template v-if="tester" #bar>
        <InboxBoardTester v-model:result="tried" :channel="channel" />
      </template>
    </SharedFlowBoard>
  </div>
</template>

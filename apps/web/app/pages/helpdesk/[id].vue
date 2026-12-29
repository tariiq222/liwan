<script setup lang="ts">
import type { PageHeaderTag } from '@liwan/ui/app/utils/pageHeaderTag'
import type { RowAction } from '@liwan/ui/app/components/shared/data/RowActions.vue'
import { formatDate, formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { STATUS_COLOR } from '@liwan/ui/app/utils/statusTone'
import type { HelpdeskAction } from '@/composables/helpdesk/useHelpdesk'
import { useHelpdeskAction, useHelpdeskReference, useHelpdeskTicket } from '@/composables/helpdesk/useHelpdesk'
import { HELPDESK_LIST_PATH } from '@/composables/helpdesk/helpdeskKeys'
import { HELPDESK_PRIORITY_TONE, HELPDESK_SLA_TONE } from '@/components/helpdesk/helpdeskStatus'
import HelpdeskMergeSection from '@/components/helpdesk/HelpdeskMergeSection.vue'
import HelpdeskOpportunityCard from '@/components/helpdesk/HelpdeskOpportunityCard.vue'
import HelpdeskThread from '@/components/helpdesk/HelpdeskThread.vue'
import HelpdeskTicketDocuments from '@/components/helpdesk/HelpdeskTicketDocuments.vue'
import HelpdeskTicketQuotations from '@/components/helpdesk/HelpdeskTicketQuotations.vue'
import HelpdeskTicketTasks from '@/components/helpdesk/HelpdeskTicketTasks.vue'
import { ApiError } from '@/composables/useApi'
import { owningListBack, recordChildTo } from '@/utils/recordListOrigin'
import { normalizedPath } from '@/utils/routePath'
import { hasFeature } from '@/modules/registry'

const route = useRoute()
const { t } = useI18n()
const { can, mayDecide } = useAccess()
const { me } = useMe()
const hydrated = useHydrated()
const id = computed(() => {
  const value = Number(route.params.id)
  return Number.isSafeInteger(value) && value > 0 ? value : 0
})
const validId = computed(() => id.value > 0)
// The edit page is a child route: this page draws the record only on the record's own path (a trailing slash included).
const isDetail = computed(() => normalizedPath(route.path) === `${HELPDESK_LIST_PATH}/${route.params.id}`)
const query = useHelpdeskTicket(id)
const reference = useHelpdeskReference(id)
const ticket = computed(() => query.data.value ?? null)
const pageError = computed(() => query.error.value ?? (!validId.value ? new ApiError(404, 'not_found', t('helpdesk.record.notFound')) : null))
const action = useHelpdeskAction()
const sourcePaths = useRecordListPaths([HELPDESK_LIST_PATH])
const backTo = computed(() => owningListBack(route.query, sourcePaths.value, route.hash))
const failure = ref<string | null>(null)
const confirmingClose = ref(false)
const editable = computed(() => !ticket.value?.stage.closed)
const canWrite = computed(() => can('helpdesk.tickets.write'))
const canRequest = computed(() => can('helpdesk.requests.read')
  && hasFeature(me.value, 'helpdesk.enabled', true)
  && ticket.value?.requester.kind === 'employee' && ticket.value.requester.id === me.value?.id)
const canUpload = computed(() => canRequest.value && can('helpdesk.requests.create'))
const canAssign = computed(() => can('helpdesk.tickets.assign'))
const canClose = computed(() => can('helpdesk.tickets.close'))
const canMerge = computed(() => can('helpdesk.tickets.merge'))
function reload() { void query.refetch() }

const headerTags = computed<PageHeaderTag[]>(() => {
  if (!ticket.value) return []
  const tags: PageHeaderTag[] = [{ label: ticket.value.stage.name, tone: ticket.value.stage.closed ? 'neutral' : 'info' }]
  tags.push({ label: t(`helpdesk.priority.${ticket.value.priority}`), tone: STATUS_COLOR[HELPDESK_PRIORITY_TONE[ticket.value.priority]] })
  if (ticket.value.sla.state !== 'none') {
    tags.push({ label: t(`helpdesk.sla.${ticket.value.sla.state}`), tone: STATUS_COLOR[HELPDESK_SLA_TONE[ticket.value.sla.state]] })
  }
  return tags
})
const stages = computed(() => (reference.data.value?.stages ?? []).filter(stage => !stage.closed || ticket.value?.stage.closed))
const stageItems = computed(() => stages.value.map(stage => ({ value: stage.id, label: stage.name })))
const assignedToMe = computed(() => ticket.value?.assignee?.id === me.value?.id)

const copyState = ref<'idle' | 'copied' | 'failed'>('idle')
let copyTimer: ReturnType<typeof setTimeout> | null = null
onBeforeUnmount(() => { if (copyTimer) clearTimeout(copyTimer) })
async function copyLink(link: string) {
  if (copyTimer) clearTimeout(copyTimer)
  try {
    await navigator.clipboard.writeText(link)
    copyState.value = 'copied'
    copyTimer = setTimeout(() => { copyState.value = 'idle' }, 3000)
  } catch {
    copyState.value = 'failed'
  }
}

async function run(body: HelpdeskAction) {
  if (!hydrated.value || !ticket.value || action.isPending.value) return
  failure.value = null
  try {
    await action.mutateAsync({ id: ticket.value.id, body })
    if (body.action === 'close') confirmingClose.value = false
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('helpdesk.record.failed')
  }
}
const assignToMe = () => run({ action: 'assign', assignee_id: me.value?.id ?? null })
const colleagueId = ref<number | null>(null)
const assignToColleague = () => run({ action: 'assign', assignee_id: colleagueId.value })
const release = () => run({ action: 'assign', assignee_id: null })
const setStage = (value: number) => run({ action: 'stage', stage_id: Number(value) })
const close = () => run({ action: 'close' })
const reopen = () => run({ action: 'reopen' })

const secondaryActions = computed<RowAction[]>(() => {
  if (!ticket.value) return []
  const items: RowAction[] = []
  if (canWrite.value && editable.value) {
    items.push({
      label: t('app.edit'),
      icon: 'i-lucide-pencil',
      to: recordChildTo(`/helpdesk/${ticket.value.id}/edit`, route.query, sourcePaths.value, route.hash),
    })
  }
  // Vendor support works no ticket itself: it assigns one to the customer's people and never takes it.
  if (canAssign.value && mayDecide.value && !assignedToMe.value) {
    items.push({
      label: t('helpdesk.record.take'),
      icon: 'i-lucide-user-check',
      onSelect: () => { void assignToMe() },
    })
  }
  if (canAssign.value && assignedToMe.value) {
    items.push({
      label: t('helpdesk.record.release'),
      icon: 'i-lucide-user-x',
      onSelect: () => { void release() },
    })
  }
  return items
})
</script>

<template>
  <SharedRecordPage
    v-if="isDetail"
    :title="ticket ? `${ticket.number} · ${ticket.subject}` : t('helpdesk.record.loading')"
    :tags="headerTags"
    :back-to="backTo"
    :back-label="t('helpdesk.title')"
    :loading="query.isLoading.value"
    :error="pageError"
    aside-first
    @retry="query.refetch"
  >
    <template v-if="ticket" #actions>
      <div class="flex flex-wrap items-center gap-2">
        <USelect
          v-if="canWrite && !ticket.stage.closed && stageItems.length"
          :model-value="ticket.stage.id"
          :items="stageItems"
          :aria-label="t('helpdesk.record.stage')"
          :disabled="!hydrated || action.isPending.value"
          data-testid="helpdesk-stage-move"
          @update:model-value="setStage"
        />
        <UButton
          v-if="canClose && !ticket.stage.closed"
          color="primary"
          variant="solid"
          icon="i-lucide-check"
          :label="t('helpdesk.record.close')"
          :disabled="!hydrated || action.isPending.value"
          :loading="action.isPending.value && confirmingClose"
          data-testid="helpdesk-close"
          @click="confirmingClose = true"
        />
        <UButton
          v-else-if="canClose && ticket.stage.closed"
          color="primary"
          variant="solid"
          icon="i-lucide-rotate-ccw"
          :label="t('helpdesk.record.reopen')"
          :disabled="!hydrated || action.isPending.value"
          :loading="action.isPending.value"
          data-testid="helpdesk-reopen"
          @click="reopen"
        />
        <SharedRowActions
          v-if="secondaryActions.length"
          :actions="secondaryActions"
          :label="t('app.actions')"
          :disabled="!hydrated || action.isPending.value"
        />
      </div>
    </template>
    <template v-if="ticket" #aside>
      <SharedPropertiesPanel :title="t('helpdesk.record.details')" data-testid="helpdesk-details">
        <SharedPropertyRow :label="t('helpdesk.record.requester')" :value="ticket.requester.name" />
        <template v-if="ticket.request_type">
          <SharedPropertyRow :label="t('helpdesk.columns.requestType')" :value="t(`helpdesk.requestTypes.${ticket.request_type}`)" data-testid="helpdesk-request-type" />
          <SharedPropertyRow v-if="ticket.request_requester" :label="t('helpdesk.record.requestRequester')" data-testid="helpdesk-request-requester">
            {{ ticket.request_requester.name }}
            <bdi dir="ltr" class="block text-xs text-muted">{{ ticket.request_requester.email }} · {{ ticket.request_requester.login }}</bdi>
          </SharedPropertyRow>
          <SharedPropertyRow v-if="ticket.request_application" :label="t('helpdesk.record.requestApplication')" :value="ticket.request_application" />
          <SharedPropertyRow v-if="ticket.request_page" :label="t('helpdesk.record.requestPage')">
            <bdi dir="ltr" class="break-all">{{ ticket.request_page }}</bdi>
          </SharedPropertyRow>
        </template>
        <SharedPropertyRow :label="t('helpdesk.record.assignee')" :value="ticket.assignee?.name ?? t('helpdesk.unassigned')" />
        <SharedPropertyRow :label="t('helpdesk.columns.team')" :value="ticket.team?.name" />
        <SharedPropertyRow :label="t('helpdesk.record.category')" :value="ticket.category?.name" />
        <SharedPropertyRow :label="t('helpdesk.record.type')" :value="ticket.type?.name" />
        <SharedPropertyRow :label="t('helpdesk.record.channel')" :value="ticket.channel?.name" />
        <SharedPropertyRow :label="t('helpdesk.record.created')">
          <bdi dir="ltr" class="tabular-nums">{{ formatDate(ticket.created_at) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow :label="t('helpdesk.record.firstResponse')">
          <bdi v-if="ticket.first_response.at" dir="ltr" class="tabular-nums">{{ formatDateTime(ticket.first_response.at) }}</bdi>
          <span v-else>{{ t('helpdesk.record.pending') }}</span>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="ticket.sla.deadline" :label="t('helpdesk.record.slaDeadline')">
          <bdi dir="ltr" class="tabular-nums">{{ formatDateTime(ticket.sla.deadline) }}</bdi>
        </SharedPropertyRow>
        <SharedPropertyRow v-if="ticket.closed_at" :label="t('helpdesk.record.closedAt')">
          <bdi dir="ltr" class="tabular-nums">{{ formatDate(ticket.closed_at) }}</bdi>
        </SharedPropertyRow>
      </SharedPropertiesPanel>
      <SharedRecordSection v-if="canAssign" variant="panel" :title="t('helpdesk.record.assignTo')">
        <div class="flex flex-col gap-2">
          <SharedPersonPicker v-model="colleagueId" :aria-label="t('helpdesk.record.assignTo')" :disabled="!hydrated || action.isPending.value" class="w-full" data-testid="helpdesk-assignee-picker" />
          <UButton
            color="neutral"
            variant="outline"
            icon="i-lucide-user-check"
            :disabled="!hydrated || !colleagueId || action.isPending.value"
            :loading="action.isPending.value"
            :label="t('helpdesk.record.assign')"
            data-testid="helpdesk-assign-colleague"
            @click="assignToColleague"
          />
        </div>
      </SharedRecordSection>
      <HelpdeskOpportunityCard :ticket-id="ticket.id" />
      <HelpdeskTicketQuotations :ticket-id="ticket.id" :closed="ticket.stage.closed" :has-customer="ticket.requester.kind !== 'guest'" />
      <HelpdeskTicketDocuments :ticket-id="ticket.id" />
      <SharedRecordSection v-if="ticket.portal_link" variant="panel" :title="t('helpdesk.record.portal')" data-testid="helpdesk-portal-link">
        <template #actions>
          <UButton
            color="neutral"
            variant="outline"
            size="sm"
            :icon="copyState === 'copied' ? 'i-lucide-check' : 'i-lucide-copy'"
            :disabled="!hydrated"
            :label="copyState === 'copied' ? t('helpdesk.record.copied') : t('helpdesk.record.copy')"
            data-testid="helpdesk-portal-copy"
            @click="copyLink(ticket.portal_link)"
          />
        </template>
        <p class="text-sm text-muted">{{ t('helpdesk.record.portalHint') }}</p>
        <UInput :model-value="ticket.portal_link" dir="ltr" readonly class="mt-2 w-full tabular-nums" :aria-label="t('helpdesk.record.portal')" data-testid="helpdesk-portal-url" />
        <p v-if="copyState === 'copied'" class="mt-2 text-xs text-success" role="status" data-testid="helpdesk-portal-copied">{{ t('helpdesk.record.copied') }}</p>
        <p v-else-if="copyState === 'failed'" class="mt-2 text-xs text-error" role="alert">{{ t('helpdesk.record.copyFailed') }}</p>
      </SharedRecordSection>
      <SharedRecordSection v-if="ticket.related.length" variant="panel" :title="t('helpdesk.record.related')">
        <ul class="flex flex-col gap-2">
          <li v-for="related in ticket.related" :key="related.id">
            <NuxtLink :to="`/helpdesk/${related.id}`" class="text-sm font-medium text-highlighted hover:underline">
              <bdi dir="ltr">{{ related.number }}</bdi> · {{ related.subject }}
            </NuxtLink>
          </li>
        </ul>
      </SharedRecordSection>
    </template>
    <template v-if="ticket">
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" class="mb-3" data-testid="helpdesk-action-error" />
      <SharedInlineConfirm
        v-if="confirmingClose"
        class="mb-3"
        :title="t('helpdesk.record.closeConfirm')"
        :confirm-label="t('helpdesk.record.close')"
        color="primary"
        :pending="action.isPending.value"
        :disabled="!hydrated"
        data-testid="helpdesk-close-confirm"
        @confirm="close"
        @cancel="confirmingClose = false"
      />
      <SharedRecordSection variant="panel" :title="t('helpdesk.record.description')" data-testid="helpdesk-description">
        <SharedRichText :html="ticket.description" />
      </SharedRecordSection>
      <HelpdeskMergeSection v-if="canMerge && !ticket.stage.closed" class="mt-4" :ticket-id="ticket.id" @merged="reload" />
      <HelpdeskTicketTasks class="mt-4" :ticket-id="ticket.id" :closed="ticket.stage.closed" />
      <HelpdeskThread
        class="mt-4"
        :ticket-id="ticket.id"
        :attachments="ticket.attachments"
        :closed="ticket.stage.closed"
        :can-write="canWrite"
        :can-request="canRequest"
        :can-upload="canUpload"
        :attachments-readonly="me?.platform?.is_demo === true"
      />
    </template>
  </SharedRecordPage>
  <NuxtPage v-else />
</template>

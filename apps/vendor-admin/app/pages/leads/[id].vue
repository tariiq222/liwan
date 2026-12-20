<script setup lang="ts">
import { LEAD_STATUSES, type LeadStatus } from '@liwan/commercial-contracts'
import { tierLabel } from '@/utils/catalogLabels'
import { isLeadConflict, leadErrorKey, leadRequestedLines, leadsReturnTo, leadSourceBadge, leadStatusBadge } from '@/utils/vendorLeads'
import { formatBusinessDateTime } from '@/utils/vendorTime'
import { useVendorLeads } from '@/composables/useVendorLeads'
definePageMeta({ capability: 'vendor.leads.manage' })
const { t, te } = useI18n(); const route = useRoute(); const hydrated = useHydrated(); const api = useVendorLeads()
const id = computed(() => String(route.params.id))
const backTo = computed(() => leadsReturnTo(route.query.returnTo))
const { data, error, pending, refresh } = await useAsyncData(() => `vendor:lead:${id.value}`, () => api.lead(id.value))
const { data: assignees, error: assigneesError, refresh: refreshAssignees } = await useAsyncData('vendor:leads:assignees', () => api.assignees())

// The controls start from the lead as last read and start over whenever it is read again (after a save or a conflict).
const NONE = 'none'
const currentAssignee = (lead: { assignee: { id: number } | null }) => (lead.assignee ? String(lead.assignee.id) : NONE)
const statusDraft = ref<LeadStatus>(data.value?.status ?? 'new')
const assigneeDraft = ref<string>(data.value ? currentAssignee(data.value) : NONE)
watch(data, lead => { if (lead) { statusDraft.value = lead.status; assigneeDraft.value = currentAssignee(lead) } })
const statusItems = computed(() => LEAD_STATUSES.map(value => ({ value, label: t(`vendor.leads.status.${value}`) })))
// The assignee now holding the lead stays selectable even when they can no longer work leads, so showing the lead changes nothing.
const assigneeItems = computed(() => {
  const items = (assignees.value?.items ?? []).map(a => ({ value: String(a.id), label: a.display_name }))
  const current = data.value?.assignee
  if (current && !items.some(item => item.value === String(current.id))) items.push({ value: String(current.id), label: current.display_name })
  return [{ value: NONE, label: t('vendor.leads.unassigned') }, ...items]
})
const dirty = computed(() => Boolean(data.value) && (statusDraft.value !== data.value!.status || assigneeDraft.value !== currentAssignee(data.value!)))
const badge = computed(() => (data.value ? leadStatusBadge(data.value.status) : null))
const sourceBadge = computed(() => (data.value ? leadSourceBadge(data.value.source) : null))
// What a tenant asked for: the topics, and the numbers it named. Never a price.
const requestedLines = computed(() => leadRequestedLines(data.value?.request?.requested, id => tierLabel(id, undefined, t, te)))
// The customer was linked: the lead comes back with its customer and a new revision, so the controls restart from it.
function linked(lead: typeof data.value) { data.value = lead }

const saving = ref(false)
const failure = ref<string | null>(null)
const saved = ref(false)
async function save() {
  const lead = data.value
  if (!hydrated.value || saving.value || !lead || !dirty.value) return
  saving.value = true; failure.value = null; saved.value = false
  // Only what changed is sent, so saving the status alone never touches an assignee who can no longer take leads.
  const body = {
    revision: lead.revision,
    ...(statusDraft.value !== lead.status ? { status: statusDraft.value } : {}),
    ...(assigneeDraft.value !== currentAssignee(lead) ? { assignee_id: assigneeDraft.value === NONE ? null : Number(assigneeDraft.value) } : {}),
  }
  try {
    data.value = await api.update(lead.id, body)
    saved.value = true
  } catch (cause) {
    failure.value = leadErrorKey(cause)
    // A failed save keeps what the person chose. Only when someone else saved first is their version loaded (the controls start over from it).
    if (isLeadConflict(cause)) await refresh()
  } finally { saving.value = false }
}
const received = computed(() => (data.value ? formatBusinessDateTime(data.value.created_at) : ''))
const updated = computed(() => (data.value ? formatBusinessDateTime(data.value.updated_at) : ''))
const utm = computed(() => Object.entries(data.value?.utm ?? {}))
</script>
<template>
<SharedRecordPage :title="data?.name ?? t('vendor.leads.detail.title')" :back-to="backTo" :loading="pending" :keep-content="!!data" :error="error" @retry="refresh">
  <template v-if="data" #summary>
    <div class="space-y-4" data-testid="lead-header">
      <div class="flex flex-wrap items-center gap-3">
        <SharedStatusBadge v-if="badge" :tone="badge.tone" :label="t(badge.labelKey)" />
        <SharedStatusBadge v-if="sourceBadge" :tone="sourceBadge.tone" :label="t(sourceBadge.labelKey)" data-testid="lead-source" />
        <span class="text-sm text-muted">{{ data.assignee?.display_name ?? t('vendor.leads.unassigned') }}</span>
      </div>
      <p class="text-sm text-muted">{{ t('vendor.leads.detail.receivedAt', { date: received }) }}</p>
    </div>
  </template>

  <div v-if="data" class="space-y-(--liwan-gap-section)">
    <SharedRecordSection :title="t('vendor.leads.detail.workTitle')">
      <div class="grid gap-4 sm:grid-cols-2">
        <UFormField :label="t('vendor.common.status')"><USelect v-model="statusDraft" :items="statusItems" value-key="value" :disabled="!hydrated || saving" class="w-full" data-testid="lead-status" /></UFormField>
        <UFormField :label="t('vendor.leads.columns.assignee')"><USelect v-model="assigneeDraft" :items="assigneeItems" value-key="value" :disabled="!hydrated || saving" class="w-full" data-testid="lead-assignee" /></UFormField>
      </div>
      <UAlert v-if="assigneesError" class="mt-3" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('vendor.leads.assigneesLoadFailed')" :actions="[{ label: t('vendor.leads.retry'), onClick: () => refreshAssignees() }]" data-testid="lead-assignees-error" />
      <UAlert v-if="failure" class="mt-3" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t(failure)" data-testid="lead-failure" />
      <UAlert v-else-if="saved" class="mt-3" color="success" variant="subtle" icon="i-lucide-check" :title="t('vendor.leads.detail.saved')" data-testid="lead-saved" />
      <div class="mt-4"><UButton color="primary" :loading="saving" :disabled="!hydrated || saving || !dirty" data-testid="lead-save" @click="save">{{ t('vendor.leads.detail.save') }}</UButton></div>
    </SharedRecordSection>

    <SharedRecordSection v-if="data.request" :title="t('vendor.leads.detail.requestTitle')">
      <dl class="grid gap-3 text-sm sm:grid-cols-2" data-testid="lead-request">
        <div class="sm:col-span-2"><dt class="text-muted">{{ t('vendor.leads.detail.topics') }}</dt><dd>{{ data.request.topics.map(topic => t(`vendor.leads.detail.topic.${topic}`)).join(' · ') }}</dd></div>
        <div v-for="line in requestedLines" :key="line.key"><dt class="text-muted">{{ t(`vendor.leads.detail.requested.${line.key}`) }}</dt><dd class="[overflow-wrap:anywhere]"><bdi dir="ltr" class="tabular-nums">{{ line.value }}</bdi></dd></div>
      </dl>
    </SharedRecordSection>

    <VendorLeadCustomerPanel :lead="data" @linked="linked" @conflict="refresh" />

    <SharedRecordSection :title="t('vendor.leads.detail.contactTitle')">
      <dl class="grid gap-3 text-sm sm:grid-cols-2">
        <div><dt class="text-muted">{{ t('vendor.leads.columns.company') }}</dt><dd dir="auto" class="[overflow-wrap:anywhere]">{{ data.company ?? t('app.notAvailable') }}</dd></div>
        <div><dt class="text-muted">{{ t('vendor.leads.columns.users') }}</dt><dd class="tabular-nums">{{ data.users ?? t('app.notAvailable') }}</dd></div>
        <div><dt class="text-muted">{{ t('vendor.leads.detail.email') }}</dt><dd class="[overflow-wrap:anywhere]"><bdi dir="ltr">{{ data.email }}</bdi></dd></div>
        <div><dt class="text-muted">{{ t('vendor.leads.detail.mobile') }}</dt><dd><bdi v-if="data.mobile" dir="ltr">{{ data.mobile }}</bdi><template v-else>{{ t('app.notAvailable') }}</template></dd></div>
        <div><dt class="text-muted">{{ t('vendor.leads.detail.language') }}</dt><dd>{{ t(`vendor.leads.detail.languages.${data.lang}`) }}</dd></div>
      </dl>
    </SharedRecordSection>

    <SharedRecordSection :title="t('vendor.leads.detail.messageTitle')"><p dir="auto" class="whitespace-pre-wrap text-sm [overflow-wrap:anywhere]" data-testid="lead-message">{{ data.message }}</p></SharedRecordSection>

    <SharedRecordSection v-if="utm.length" :title="t('vendor.leads.detail.sourceTitle')">
      <dl class="grid gap-3 text-sm sm:grid-cols-2"><div v-for="[key, value] in utm" :key="key"><dt class="text-muted">{{ key }}</dt><dd class="[overflow-wrap:anywhere]"><bdi dir="ltr">{{ value }}</bdi></dd></div></dl>
    </SharedRecordSection>

    <p class="text-xs text-muted">{{ t('vendor.leads.detail.updatedAt', { date: updated }) }}</p>
  </div>
</SharedRecordPage>
  <SharedUnsavedChanges :dirty="dirty" />
</template>

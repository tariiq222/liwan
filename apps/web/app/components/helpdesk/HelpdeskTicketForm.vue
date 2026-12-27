<script setup lang="ts">
import type { RouteLocationRaw } from 'vue-router'
import type { HelpdeskTicket, HelpdeskTicketCreate } from '@liwan/contracts'
import { focusFormField, type ErrorSummaryItem } from '@liwan/ui/app/utils/formErrors'
import { plainTextFromHtml } from '@/utils/meetingMinutesForm'
import { initialTicketTeam } from '@/composables/helpdesk/helpdeskKeys'
import { useHelpdeskReference, useCreateHelpdeskTicket, useUpdateHelpdeskTicket } from '@/composables/helpdesk/useHelpdesk'

// The create form of the route-backed panel and the edit page of a ticket: subject, description, the team and the
// classification, plus the customer when an agent opens the ticket for one. The server validates every value again.
// `forCustomer` stays undefined when absent (a Boolean prop would read false), so the agent's own right decides the picker.
const props = withDefaults(
  defineProps<{ ticket?: HelpdeskTicket | null; backTo: RouteLocationRaw; forCustomer?: boolean }>(),
  { ticket: undefined, forCustomer: undefined },
)
const emit = defineEmits<{ saved: [ticket: HelpdeskTicket] }>()
const { t } = useI18n()
const { can } = useAccess()
// A field the server rendered from a record value and the browser hydrated with another would drop what the user
// typed, so the form stays disabled until hydration finished (the same rule the ticket thread follows).
const hydrated = useHydrated()
// An edit picks from the lists of the company that owns the ticket, which may be a branch of the working company.
const reference = useHelpdeskReference(() => props.ticket?.id ?? null)
const create = useCreateHelpdeskTicket()
const patch = useUpdateHelpdeskTicket()
const router = useRouter()
const editing = computed(() => Boolean(props.ticket))
const pending = computed(() => create.isPending.value || patch.isPending.value)
const off = computed(() => !hydrated.value || pending.value)

const initialDescription = plainTextFromHtml(props.ticket?.description)
const subject = ref(props.ticket?.subject ?? '')
const description = ref(initialDescription)
const teamId = ref<number | undefined>(props.ticket?.team?.id ?? undefined)
const categoryId = ref<number | undefined>(props.ticket?.category?.id ?? undefined)
const typeId = ref<number | undefined>(props.ticket?.type?.id ?? undefined)
const channelId = ref<number | undefined>(props.ticket?.channel?.id ?? undefined)
const priority = ref(props.ticket?.priority ?? 'medium')
const customerId = ref<number | null>(null)
const customerName = ref('')
const attempted = ref(false)
const savedFlag = ref(false)
const failure = ref<string | null>(null)
const formEl = ref<HTMLFormElement | null>(null)
const summaryRef = ref<{ focus: () => void } | null>(null)

const priorityItems = computed(() => (['low', 'medium', 'high', 'urgent'] as const)
  .map(value => ({ value, label: t(`helpdesk.priority.${value}`) })))
const teamItems = computed(() => (reference.data.value?.teams ?? []).map(team => ({ value: team.id, label: team.name })))
const categoryItems = computed(() => (reference.data.value?.categories ?? []).map(row => ({ value: row.id, label: row.name })))
const typeItems = computed(() => (reference.data.value?.types ?? []).map(row => ({ value: row.id, label: row.name })))
const channelItems = computed(() => (reference.data.value?.channels ?? []).map(row => ({ value: row.id, label: row.name })))
const noTeams = computed(() => !reference.isLoading.value && !reference.error.value && Boolean(reference.data.value) && teamItems.value.length === 0)

// Immediate: the panel opens over the list, which has already loaded the reference, so no later change would fire.
watch(() => reference.data.value, (value) => {
  if (editing.value || !value) return
  teamId.value ??= initialTicketTeam(value)
}, { immediate: true })

const canPickCustomer = computed(() => props.forCustomer ?? can('helpdesk.tickets.write'))
const subjectError = computed(() => !subject.value.trim() ? t('helpdesk.form.subjectRequired') : undefined)
const descriptionError = computed(() => !description.value.trim() ? t('helpdesk.form.descriptionRequired') : undefined)

const summaryErrors = computed<ErrorSummaryItem[]>(() => {
  if (!attempted.value) return []
  const list: ErrorSummaryItem[] = []
  if (subjectError.value) list.push({ field: 'helpdesk-subject', message: subjectError.value })
  if (descriptionError.value) list.push({ field: 'helpdesk-description', message: descriptionError.value })
  return list
})

const dirty = computed(() => {
  if (savedFlag.value) return false
  if (editing.value && props.ticket) {
    return subject.value !== props.ticket.subject
      || description.value !== initialDescription
      || teamId.value !== (props.ticket.team?.id ?? undefined)
      || categoryId.value !== (props.ticket.category?.id ?? undefined)
      || typeId.value !== (props.ticket.type?.id ?? undefined)
      || channelId.value !== (props.ticket.channel?.id ?? undefined)
      || priority.value !== props.ticket.priority
  }
  return Boolean(subject.value.trim() || description.value.trim() || categoryId.value || typeId.value || channelId.value || customerId.value)
})

function customerChosen(customer: { id: number; name: string } | null) {
  customerName.value = customer?.name ?? ''
}

async function submit() {
  attempted.value = true
  failure.value = null
  if (off.value) return
  if (summaryErrors.value.length) {
    await nextTick()
    if (formEl.value && summaryErrors.value[0]) focusFormField(formEl.value, summaryErrors.value[0].field)
    else summaryRef.value?.focus()
    return
  }
  try {
    const body: HelpdeskTicketCreate = {
      subject: subject.value.trim(),
      description: description.value.trim(),
      priority: priority.value as HelpdeskTicketCreate['priority'],
      ...(teamId.value ? { team_id: teamId.value } : {}),
      ...(categoryId.value ? { category_id: categoryId.value } : {}),
      ...(typeId.value ? { type_id: typeId.value } : {}),
      ...(channelId.value ? { channel_id: channelId.value } : {}),
      ...(customerId.value ? { customer_id: customerId.value } : {}),
    }
    const saved = editing.value
      ? await patch.mutateAsync({ id: props.ticket!.id, body })
      : await create.mutateAsync(body)
    savedFlag.value = true
    emit('saved', saved)
    if (editing.value) await router.replace(props.backTo)
  } catch (cause) {
    failure.value = cause instanceof Error ? cause.message : t('helpdesk.form.failed')
  }
}
const saveLabel = computed(() => editing.value ? t('helpdesk.form.save') : t('helpdesk.form.create'))
</script>

<template>
  <form ref="formEl" class="liwan-form" novalidate data-testid="helpdesk-form" @submit.prevent="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <SharedErrorSummary ref="summaryRef" :title="t('helpdesk.form.errorSummary')" :errors="summaryErrors" />
    <UAlert
      v-if="noTeams"
      color="warning"
      variant="subtle"
      icon="i-lucide-users"
      :title="t('helpdesk.form.noTeamsTitle')"
      :description="t('helpdesk.form.noTeamsBody')"
      data-testid="helpdesk-no-teams-nudge"
    >
      <template v-if="can('helpdesk.settings.read')" #actions>
        <UButton color="neutral" variant="outline" to="/settings/apps/helpdesk" :label="t('helpdesk.form.manageTeams')" />
      </template>
    </UAlert>
    <UAlert v-if="failure" role="alert" color="error" variant="subtle" :title="failure" data-testid="helpdesk-form-error" />

    <SharedFormSection :panel="editing" :title="editing ? t('helpdesk.form.section') : undefined">
      <SharedFormField :label="t('helpdesk.form.subject')" name="helpdesk-subject" required :error="subjectError" :submitted="attempted" class="liwan-span-full">
        <UInput v-model="subject" class="w-full" :maxlength="200" :disabled="off" data-testid="helpdesk-subject" />
      </SharedFormField>
      <SharedFormField :label="t('helpdesk.form.description')" name="helpdesk-description" required :error="descriptionError" :submitted="attempted" class="liwan-span-full">
        <UTextarea v-model="description" class="w-full" :rows="6" :disabled="off" data-testid="helpdesk-description" />
      </SharedFormField>
      <SharedFormField :label="t('helpdesk.form.team')" name="helpdesk-team">
        <USelect v-model="teamId" class="w-full" :items="teamItems" :disabled="off || (editing && !can('helpdesk.tickets.assign'))" data-testid="helpdesk-team-select" />
      </SharedFormField>
      <SharedFormField :label="t('helpdesk.form.priority')" name="helpdesk-priority">
        <USelect v-model="priority" class="w-full" :items="priorityItems" :disabled="off" data-testid="helpdesk-priority-select" />
      </SharedFormField>
      <SharedFormField :label="t('helpdesk.form.category')" name="helpdesk-category">
        <USelect v-model="categoryId" class="w-full" :items="categoryItems" :placeholder="t('helpdesk.form.none')" :disabled="off" data-testid="helpdesk-category" />
      </SharedFormField>
      <SharedFormField v-if="can('helpdesk.tickets.read')" :label="t('helpdesk.form.type')" name="helpdesk-type">
        <USelect v-model="typeId" class="w-full" :items="typeItems" :placeholder="t('helpdesk.form.none')" :disabled="off" data-testid="helpdesk-type" />
      </SharedFormField>
      <SharedFormField :label="t('helpdesk.form.channel')" name="helpdesk-channel">
        <USelect v-model="channelId" class="w-full" :items="channelItems" :placeholder="t('helpdesk.form.none')" :disabled="off" data-testid="helpdesk-channel" />
      </SharedFormField>
      <SharedFormField v-if="canPickCustomer && !editing" :label="t('helpdesk.form.customer')" name="helpdesk-customer" :help="t('helpdesk.form.customerHelp')" class="liwan-span-full">
        <SharedCustomerPicker
          v-model="customerId"
          :selected="customerId ? { id: customerId, name: customerName } : null"
          :disabled="off"
          :aria-label="t('helpdesk.form.customer')"
          @resolve="customerChosen"
        />
      </SharedFormField>
    </SharedFormSection>

    <SharedFormActions>
      <div class="ms-auto flex flex-wrap items-center gap-2">
        <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="pending" :label="t('app.cancel')" />
        <UButton
          type="submit"
          :icon="editing ? undefined : 'i-lucide-plus'"
          :disabled="off"
          :loading="pending"
          :label="saveLabel"
          data-testid="helpdesk-save"
        />
      </div>
    </SharedFormActions>
  </form>
</template>

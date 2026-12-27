<script setup lang="ts">
import type { OperationProcess, OperationRequest } from '@liwan/contracts'
import { refDebounced } from '@vueuse/core'
import { createOperationSubmitGuard, operationErrorKey, requestFormErrors } from '@/composables/operations/forms'
import { useOperationTargets } from '@/composables/operations/useOperations'

export interface RequestFormPayload { name: string; description: string; process_id?: number; target_id?: number; revision?: number }
const props = withDefaults(defineProps<{
  record?: OperationRequest
  processes?: OperationProcess[]
  loading?: boolean
  processError?: unknown
  selectionLocked?: boolean
  disabled?: boolean
  backTo: string
  refresh?: () => Promise<OperationRequest>
  save: (body: RequestFormPayload, options?: { submitAfter?: boolean }) => Promise<OperationRequest>
}>(), { processes: () => [] })
const emit = defineEmits<{ saved: [record: OperationRequest] }>()
const { t } = useI18n()
const { can } = useAccess()
const hydrated = useHydrated()
const formEl = ref<HTMLFormElement | null>(null)
const name = ref(props.record?.name ?? '')
const description = ref(props.record?.description ?? '')
const processId = ref<number | undefined>(props.record?.process.id)
const targetId = ref<number | undefined>()
const selectedTarget = ref<{ id: number; name: string } | null>(null)
const targetSearch = ref('')
const targetQuery = refDebounced(targetSearch, 300)
const acceptedRevision = ref(props.record?.revision)
const attempted = ref(false)
const error = ref<unknown>(null)
const reloadRequested = ref(false)
const gate = createOperationSubmitGuard()
const pending = gate.pending
const submittingAction = ref<'draft' | 'submit' | null>(null)
const canManageProcesses = computed(() => can('operations.processes.manage'))
const selectedProcess = computed(() => props.processes.find(process => process.id === processId.value))
const needsTarget = computed(() => !props.record && !!selectedProcess.value && selectedProcess.value.execution_kind !== 'approval')
const targets = useOperationTargets(computed(() => processId.value ?? null), needsTarget, targetQuery)
const targetItems = computed(() => {
  const items = (targets.data.value?.items ?? []).map(target => ({ label: target.name, value: target.id }))
  if (selectedTarget.value && !items.some(item => item.value === selectedTarget.value!.id)) {
    items.unshift({ label: selectedTarget.value.name, value: selectedTarget.value.id })
  }
  return items
})
watch(processId, () => { targetId.value = undefined; selectedTarget.value = null; targetSearch.value = '' }, { flush: 'sync' })
watch([targetId, () => targets.data.value?.items], ([id, items]) => {
  if (!id) { selectedTarget.value = null; return }
  const match = items?.find(target => target.id === id)
  if (match) selectedTarget.value = { id: match.id, name: match.name }
}, { flush: 'sync' })
function snapshot() { return JSON.stringify([name.value, description.value, processId.value, targetId.value]) }
const baseline = ref(snapshot())
const dirty = computed(() => snapshot() !== baseline.value)
const formErrors = computed(() => {
  const errors = requestFormErrors({ name: name.value, process_id: processId.value ?? null }, !!props.record)
  if (!props.record && processId.value && !selectedProcess.value) errors.process_id = 'unavailableProcess'
  const validTarget = !!targetId.value && (selectedTarget.value?.id === targetId.value || !!targets.data.value?.items.some(target => target.id === targetId.value))
  if (needsTarget.value && !validTarget) errors.target_id = 'required'
  return errors
})
function fieldError(field: string) {
  const client = attempted.value ? formErrors.value[field] : undefined
  const server = error.value as { field?: string; message?: string } | null
  return client ? t(`operations.errors.${client}`) : server?.field === field ? server.message : undefined
}
const noProcesses = computed(() => !props.record && !props.loading && !props.processes.length)
const processDisabled = computed(() => !hydrated.value || pending.value || props.disabled || props.loading || !!props.processError)
const blocked = computed(() => processDisabled.value || noProcesses.value || (needsTarget.value && (targets.isPending.value || !!targets.error.value)))
// Creating a request always left a draft, and sending it took a second visit to the record. The second button says
// what it does in the label, so one confirm is enough.
const submitAfter = ref(false)
// The form's submit event and the «create and submit» button are two entry points: the event is not a boolean.
async function submit() { await runSave(false) }
async function submitAndSend() { await runSave(true) }
async function runSave(submitNow: boolean) {
  submitAfter.value = submitNow
  if (blocked.value) return
  attempted.value = true
  if (Object.keys(formErrors.value).length) {
    await nextTick()
    const firstField = (['name', 'process_id', 'target_id'] as const).find(field => formErrors.value[field])
    if (firstField && typeof document !== 'undefined') {
      const idMap = { name: 'operation-request-name', process_id: 'operation-request-process', target_id: 'operation-request-target' }
      const targetEl = formEl.value?.querySelector<HTMLElement>(`#${idMap[firstField]}`) ?? document.getElementById(idMap[firstField])
      targetEl?.focus()
    }
    return
  }
  await gate.run(async () => {
    submittingAction.value = submitNow ? 'submit' : 'draft'
    error.value = null
    try {
      const body: RequestFormPayload = { name: name.value.trim(), description: description.value }
      if (props.record) body.revision = acceptedRevision.value
      else { body.process_id = processId.value; if (needsTarget.value) body.target_id = targetId.value }
      const record = await props.save(body, { submitAfter: submitAfter.value })
      acceptedRevision.value = record.revision
      baseline.value = snapshot()
      await nextTick()
      emit('saved', record)
    } catch (e) { error.value = e } finally { submittingAction.value = null }
  })
}
async function requestReload() {
  if (dirty.value) reloadRequested.value = true
  else await reload()
}
async function reload() {
  if (!hydrated.value || pending.value || !props.refresh) return
  await gate.run(async () => {
    try {
      const current = await props.refresh!()
      name.value = current.name; description.value = current.description; processId.value = current.process.id
      acceptedRevision.value = current.revision
      baseline.value = snapshot(); error.value = null; attempted.value = false; reloadRequested.value = false
    } catch (e) { error.value = e }
  })
}
</script>
<template>
  <form ref="formEl" class="liwan-form" novalidate @submit.prevent="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <UAlert v-if="processError || (needsTarget && targets.error.value) || error" role="alert" color="error" variant="subtle" :title="t(`operations.errors.${operationErrorKey(error ?? processError ?? targets.error.value)}`)"><template v-if="refresh && operationErrorKey(error) === 'conflict'" #actions><UButton color="neutral" variant="outline" :disabled="!hydrated || pending" :label="t('operations.refresh')" @click="requestReload" /></template></UAlert>
    <SharedInlineConfirm v-if="reloadRequested" :title="t('operations.reloadDraft')" :description="t('operations.reloadDraftHelp')" :confirm-label="t('operations.refresh')" color="warning" :disabled="!hydrated || pending" :pending="pending" @confirm="reload" @cancel="reloadRequested = false" />
    <UAlert v-else-if="noProcesses && !processError" color="warning" variant="subtle" :title="t('operations.noPublishedProcesses')"><template v-if="canManageProcesses" #actions><UButton color="neutral" variant="outline" to="/settings/apps/operations/processes" :disabled="!hydrated" :label="t('operations.manageProcesses')" /></template></UAlert>
    <SharedFormSection panel :title="t('operations.requestInformation')">
      <div class="grid gap-4">
        <UFormField name="name" :label="t('operations.name')" required :error="fieldError('name')"><UInput id="operation-request-name" v-model="name" class="w-full" :disabled="!hydrated || pending || disabled" required /></UFormField>
        <UFormField v-if="!record" name="process_id" :label="t('operations.process')" required :error="fieldError('process_id')"><USelect id="operation-request-process" v-model="processId" :items="processes.map(process => ({ label: process.name, value: process.id }))" :placeholder="t('operations.chooseProcess')" class="w-full" :disabled="processDisabled || noProcesses || selectionLocked" /></UFormField>
        <p v-else class="text-sm text-muted">{{ t('operations.process') }}: {{ record.process.name }}</p>
        <UFormField v-if="needsTarget" name="target_id" :label="t('operations.target')" required :error="fieldError('target_id')">
          <USelectMenu id="operation-request-target" v-model="targetId" v-model:search-term="targetSearch" value-key="value" :ignore-filter="true" :items="targetItems" :placeholder="t('operations.chooseTarget')" :search-input="{ placeholder: t('operations.searchTargets') }" :loading="targets.isPending.value || targetSearch !== targetQuery" class="w-full" :disabled="processDisabled || selectionLocked" />
        </UFormField>
        <UAlert v-if="needsTarget && !targets.isPending.value && !targets.error.value && !targets.data.value?.items.length && !targetSearch.trim()" color="warning" variant="subtle" :title="t('operations.noTargets')" />
        <UFormField name="description" :label="t('operations.description')" :error="fieldError('description')"><UTextarea v-model="description" :rows="5" class="w-full" :disabled="!hydrated || pending || disabled" /></UFormField>
      </div>
    </SharedFormSection>
    <SharedFormActions><div class="ms-auto flex flex-wrap gap-2"><UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="!hydrated || pending" :label="t('operations.cancel')" /><UButton v-if="!record" type="button" color="neutral" variant="outline" :disabled="blocked" :loading="pending && submittingAction === 'submit'" :label="t('operations.createAndSubmit')" data-testid="request-create-and-submit" @click="submitAndSend" />
          <UButton type="submit" :icon="record ? undefined : 'i-lucide-plus'" :disabled="blocked" :loading="pending && submittingAction === 'draft'" :label="t(record ? 'operations.save' : 'operations.create')" /></div></SharedFormActions>
  </form>
</template>

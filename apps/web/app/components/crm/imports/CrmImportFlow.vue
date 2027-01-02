<script setup lang="ts">
import type { CrmImportColumns, CrmImportFile, CrmImportPreview, CrmImportRequest } from '@liwan/contracts'
import CrmImportMappingStep from './CrmImportMappingStep.vue'
import CrmImportPreviewStep from './CrmImportPreviewStep.vue'
import CrmImportUploadStep from './CrmImportUploadStep.vue'
import { useCrmImportActions, useCrmImportMappings } from '@/composables/crm/useCrmImports'
import { useCrmSourceChoices } from '@/composables/crm/useCrmLists'
import { useCrmSettings } from '@/composables/crm/useCrmSettings'
import { useCrmTerms } from '@/composables/crm/useCrmTerms'
import { CRM_LIST_PATH } from '@/utils/crmOpportunity'
import { crmImportErrorMessage, importFileMessageKey, importFileProblem, mappingBody, mappingIsComplete, readImportFile, type MappingDraft } from '@/utils/crmImport'

// The import in three steps inside the route-backed action modal: the file, the column mapping with the source (and the agent
// when distribution is "on import"), then the preview and the confirmation. Nothing is created before the last button.
type Step = 'upload' | 'mapping' | 'preview'

const props = defineProps<{ cancelTo: string }>()
const emit = defineEmits<{ 'preview-invalidated': [] }>()
const step = defineModel<Step>('step', { default: 'upload' })
const { t } = useI18n()
const toast = useToast()
const { can } = useAccess()
const { term } = useCrmTerms()
const actions = useCrmImportActions()
const profiles = useCrmImportMappings()
const sources = useCrmSourceChoices()
const settings = useCrmSettings()

const file = ref<CrmImportFile | null>(null)
const info = ref<{ columns: string[]; rows: number } | null>(null)
const reading = ref(false)
const fileError = ref('')
const mapping = ref<MappingDraft>({})
const profileId = ref<number | null>(null)
const sourceId = ref<number | undefined>()
const agentId = ref<number | null>(null)
const saveProfile = ref(false)
const profileName = ref('')
const preview = ref<CrmImportPreview | null>(null)
const mappingError = ref('')
const confirmError = ref('')
const checking = ref(false)
const finished = ref(false)
const upload = ref<{ reset: () => void } | null>(null)

// The mode is known to those who read the settings; an importer without that capability sees an optional picker.
const agentMode = computed<'required' | 'optional' | 'none'>(() => {
  if (!can('crm.leads.assign')) return 'none'
  if (!can('crm.settings.read')) return 'optional'
  const mode = settings.data.value?.values.distribution_mode
  return mode === 'on_import' ? 'required' : 'none'
})
const fileInfo = computed(() => (file.value && info.value ? t('crm.imports.flow.upload.info', { name: file.value.file_name, columns: info.value.columns.length, rows: info.value.rows }) : ''))
const dirty = computed(() => file.value !== null && !finished.value)
const busy = computed(() => reading.value || checking.value)
const chosenAgent = computed(() => (agentMode.value !== 'none' ? agentId.value : null))
const errorStep = computed<Step | null>(() => (
  fileError.value ? 'upload'
    : mappingError.value ? 'mapping'
      : confirmError.value ? 'preview'
        : null
))

watch(step, () => {
  fileError.value = ''
  mappingError.value = ''
  confirmError.value = ''
})

watch([mapping, profileId, sourceId, agentId, saveProfile, profileName], () => {
  if (!preview.value || step.value !== 'mapping') return
  preview.value = null
  emit('preview-invalidated')
}, { deep: true })

function requestBody(): CrmImportRequest | null {
  if (!file.value || !sourceId.value) return null
  const columns = profileId.value === null ? mappingBody(mapping.value) : null
  if (profileId.value === null && !columns) return null
  const body: CrmImportRequest = { ...file.value, source_id: sourceId.value }
  if (columns) body.mapping = columns
  else body.mapping_profile = profileId.value
  if (chosenAgent.value) body.user_id = chosenAgent.value
  return body
}

async function choose(chosen: File) {
  if (busy.value) return
  fileError.value = ''
  const problem = importFileProblem(chosen)
  if (problem) {
    fileError.value = t(importFileMessageKey(problem))
    upload.value?.reset()
    return
  }
  reading.value = true
  try {
    const read = await readImportFile(chosen)
    const result = await actions.columns.mutateAsync(read)
    if (step.value !== 'upload') return
    file.value = read
    info.value = result
    mapping.value = {}
    profileId.value = null
    preview.value = null
    step.value = 'mapping'
    emit('preview-invalidated')
  } catch (error) {
    if (step.value === 'upload') {
      fileError.value = crmImportErrorMessage(error, t)
      upload.value?.reset()
    }
  } finally {
    reading.value = false
  }
}

async function toPreview() {
  if (busy.value) return
  mappingError.value = ''
  const body = requestBody()
  const needsAgent = agentMode.value === 'required' && !agentId.value
  if (!body || needsAgent || (saveProfile.value && !profileName.value.trim())) {
    mappingError.value = t(needsAgent && mappingIsComplete(mapping.value) && sourceId.value ? 'crm.imports.flow.mapping.agentRequired' : 'crm.imports.flow.mapping.required')
    return
  }
  checking.value = true
  try {
    const result = await actions.preview.mutateAsync(body)
    if (step.value !== 'mapping') return
    preview.value = result
    confirmError.value = ''
    step.value = 'preview'
  } catch (error) {
    if (step.value === 'mapping') {
      mappingError.value = crmImportErrorMessage(error, t, { agentChosen: Boolean(chosenAgent.value) })
    }
  } finally {
    checking.value = false
  }
}

// The saved mapping is created here, with the import: a name already taken is refused before any record exists, and
// the import then goes by the new profile's id.
async function saveChosenProfile(columns: CrmImportColumns) {
  const saved = await actions.saveMapping.mutateAsync({ name: profileName.value.trim(), columns })
  profileId.value = saved.id
  saveProfile.value = false
}

async function commitImport() {
  if (!requestBody() || busy.value) return
  confirmError.value = ''
  checking.value = true
  try {
    const columns = mappingBody(mapping.value)
    if (saveProfile.value && profileId.value === null && columns) await saveChosenProfile(columns)
    const batch = await actions.commit.mutateAsync(requestBody()!)
    finished.value = true
    toast.add({ title: t('crm.imports.flow.preview.done', { count: batch.created, name: batch.file_name }), color: 'success' })
    await navigateTo(CRM_LIST_PATH)
  } catch (error) {
    confirmError.value = crmImportErrorMessage(error, t, { agentChosen: Boolean(chosenAgent.value) })
  } finally {
    checking.value = false
  }
}

async function removeProfile(id: number) {
  try {
    await actions.deleteMapping.mutateAsync(id)
  } catch (error) {
    mappingError.value = crmImportErrorMessage(error, t)
  }
}

function back() {
  mappingError.value = ''
  confirmError.value = ''
  step.value = step.value === 'preview' ? 'mapping' : 'upload'
}
const submit = () => (step.value === 'mapping' ? toPreview() : step.value === 'preview' ? commitImport() : undefined)

defineExpose({ errorStep, busy })
</script>

<template>
  <UForm novalidate :state="{}" class="liwan-form" data-testid="crm-import-flow" @submit="submit">
    <SharedUnsavedChanges :dirty="dirty" />
    <div class="grid gap-(--liwan-gap-card)">
      <p v-if="fileInfo" class="text-sm text-muted" data-testid="crm-import-file-info"><bdi>{{ fileInfo }}</bdi></p>
      <CrmImportUploadStep v-if="step === 'upload'" ref="upload" :reading="reading" :error="fileError" @choose="choose" />
      <CrmImportMappingStep
        v-else-if="step === 'mapping' && info"
        v-model:mapping="mapping" v-model:profile-id="profileId" v-model:source-id="sourceId" v-model:agent-id="agentId"
        v-model:save-profile="saveProfile" v-model:profile-name="profileName"
        :columns="info.columns" :profiles="profiles.data.value?.items ?? []" :sources="sources.data.value?.items ?? []" :agent-mode="agentMode"
        :package-label="term('package', 'one')" :error="mappingError" :pending="checking" :deleting="actions.deleteMapping.isPending.value" @delete-profile="removeProfile"
      />
      <template v-else-if="step === 'preview' && preview">
        <CrmImportPreviewStep :preview="preview" />
        <UAlert v-if="confirmError" role="alert" color="error" variant="subtle" :description="confirmError" data-testid="crm-import-confirm-error" />
      </template>
    </div>
    <SharedFormActions>
      <UButton v-if="step === 'upload'" color="neutral" variant="outline" :to="props.cancelTo" :disabled="busy" :label="t('app.cancel')" />
      <UButton
        v-else
        type="button"
        color="neutral"
        variant="outline"
        icon="i-lucide-arrow-left"
        :ui="{ leadingIcon: 'rtl:rotate-180' }"
        :disabled="checking"
        :label="t('crm.imports.flow.back')"
        data-testid="crm-import-back"
        @click="back"
      />
      <UButton
        v-if="step === 'mapping'"
        type="submit"
        class="ms-auto"
        trailing-icon="i-lucide-arrow-right"
        :ui="{ trailingIcon: 'rtl:rotate-180' }"
        :loading="checking"
        :disabled="checking"
        :label="t('crm.imports.flow.next')"
        data-testid="crm-import-next"
      />
      <UButton
        v-else-if="step === 'preview'"
        type="submit"
        class="ms-auto"
        icon="i-lucide-check"
        :loading="checking"
        :disabled="checking || !preview?.new"
        :label="t('crm.imports.flow.preview.confirm', { count: preview?.new ?? 0 })"
        data-testid="crm-import-confirm"
      />
    </SharedFormActions>
  </UForm>
</template>

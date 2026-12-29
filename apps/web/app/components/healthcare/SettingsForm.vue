<script setup lang="ts">
import type { HealthcareSettings, HealthcareSettingsValues } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { useUpdateHealthcareSettings } from '@/composables/healthcare/useHealthcareSettings'
import { useSettingsForm } from '@/composables/settings/useSettingsForm'
import { HEALTHCARE_SETTINGS_SECTIONS, type HealthcareSettingName, type HealthcareSettingsSection } from './settingsFields'

// One card of the company's healthcare settings. The cards share one revision: each sends only the settings it changed,
// with the newest revision the page knows. Choices and bounds come from the response's `options`. The parent keys the
// card by user and company, so an unsaved edit never outlives the identity it was made for.
const props = defineProps<{
  section: HealthcareSettingsSection
  settings: HealthcareSettings
  canEdit: boolean
  /** The working company is the tenant's root: only there is the patient file sharing changed. */
  inRootCompany: boolean
  reload: () => Promise<HealthcareSettings>
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const { mutateAsync: update } = useUpdateHealthcareSettings()

type Draft = Partial<Record<HealthcareSettingName, string | number | boolean>>
const names: readonly HealthcareSettingName[] = HEALTHCARE_SETTINGS_SECTIONS[props.section]
const pick = (values: HealthcareSettingsValues): Draft => Object.fromEntries(names.map(name => [name, values[name]]))

/** The last refusal that named a field of this card; it stays on the field until its value changes. */
const refusal = ref<{ field: HealthcareSettingName; message: string; value: Draft[HealthcareSettingName] } | null>(null)

const { draft, state, save, revert, reload } = useSettingsForm<HealthcareSettings, Draft>({
  source: () => props.settings,
  read: settings => pick(settings.values),
  save: async (values, latest) => {
    const invalid = names.find(name => clientError(name))
    if (invalid) throw new ApiError(422, 'invalid', clientError(invalid)!, invalid)
    const changed = Object.fromEntries(names.filter(name => values[name] !== latest.values[name]).map(name => [name, values[name]]))
    // Someone else already saved the same values: there is nothing to send.
    if (!Object.keys(changed).length) return latest
    try {
      return await update({ revision: latest.revision, values: changed })
    } catch (error) {
      throw explain(error)
    }
  },
  reload: () => props.reload(),
})

const isBoolean = (name: HealthcareSettingName) => typeof props.settings.values[name] === 'boolean'
const switches = computed(() => names.filter(isBoolean))
const fields = computed(() => names.filter(name => !isBoolean(name)))
// A card that opens with a switch reads its switches first; the data fields are one grid either way.
const blocks = isBoolean(names[0]!) ? ['switches', 'fields'] as const : ['fields', 'switches'] as const

const locked = computed(() => !hydrated.value || !props.canEdit || state.value.saving || state.value.reloading || state.value.conflict)
const rootOnly = (name: HealthcareSettingName) => name === 'patient_sharing' && !props.inRootCompany

type EnumName = 'patient_sharing' | 'identity_required' | 'record_visibility' | 'confidential_presence' | 'visiting_note_policy' | 'expired_license_policy'
type RangeName = 'unsigned_note_reminder_hours' | 'prescription_valid_days' | 'clinical_retention_years'
const isChoice = (name: HealthcareSettingName): name is EnumName => Array.isArray((props.settings.options as Record<string, unknown>)[name])
const isNumber = (name: HealthcareSettingName): name is RangeName => typeof props.settings.values[name] === 'number'
const choices = (name: EnumName): { value: string; label: string }[] => props.settings.options[name].map(value => ({ value, label: t(`healthcare.settings.options.${name}.${value}`) }))

/** The limits the response states for a field, for the texts that name them. */
function bounds(name: HealthcareSettingName): Record<string, number> {
  if (isNumber(name)) return props.settings.options[name]
  return name === 'file_number_prefix' ? { max: props.settings.options.file_number_prefix.max_length } : {}
}
/** The text of a value the server would refuse, told at its field before it is sent. */
function invalidText(name: HealthcareSettingName): string {
  if (isNumber(name)) return t('healthcare.settings.errors.range', bounds(name))
  if (name === 'file_number_prefix') return t('healthcare.settings.errors.prefix', bounds(name))
  return t('healthcare.settings.errors.invalid')
}
function clientError(name: HealthcareSettingName): string | undefined {
  const value = draft.value[name]
  if (isNumber(name)) {
    const { min, max } = props.settings.options[name]
    return Number.isInteger(value) && (value as number) >= min && (value as number) <= max ? undefined : invalidText(name)
  }
  if (name === 'file_number_prefix') {
    const { pattern, max_length: max } = props.settings.options.file_number_prefix
    return typeof value === 'string' && value.length <= max && new RegExp(`^(?:${pattern})$`).test(value) ? undefined : invalidText(name)
  }
  return undefined
}
const fieldError = (name: HealthcareSettingName) =>
  clientError(name) ?? (refusal.value?.field === name && refusal.value.value === draft.value[name] ? refusal.value.message : undefined)

/** A refusal in the manager's language, with the same status, code and field; a stale revision keeps its own handling. */
function explain(error: unknown): unknown {
  if (!(error instanceof ApiError) || (error.status !== 403 && error.status !== 422)) return error
  const field = names.find(name => name === error.field)
  let message = error.status === 422 ? t('healthcare.settings.errors.invalid') : t('errors.forbidden')
  if (field) {
    if (error.status === 422) message = invalidText(field)
    else if (field === 'patient_sharing') message = t('healthcare.settings.rootOnly')
    refusal.value = { field, message, value: draft.value[field] }
  }
  return new ApiError(error.status, error.code, message, error.field)
}

function set(name: HealthcareSettingName, value: unknown) {
  draft.value = { ...draft.value, [name]: value ?? undefined }
}
async function submit() {
  if (!hydrated.value || !props.canEdit) return
  refusal.value = null
  // Saving disables the fields, so a save from inside one (Enter) drops focus on the page: give it back.
  const active = typeof document === 'undefined' ? null : document.activeElement as HTMLElement | null
  await save()
  await nextTick()
  if (active && active !== document.body && document.activeElement === document.body) active.focus()
}
</script>

<template>
  <SharedSettingsCard
    :id="section" v-bind="state" :title="t(`healthcare.settings.sections.${section}.title`)" :description="t(`healthcare.settings.sections.${section}.hint`)"
    :can-edit="canEdit" :data-testid="`healthcare-settings-${section}`" @save="submit" @revert="revert" @reload="reload"
  >
    <template v-for="block in blocks" :key="block">
      <div v-if="block === 'fields' && fields.length" class="liwan-auto-grid liwan-field-grid liwan-setting-fields">
        <UFormField v-for="name in fields" :key="name" :name="name" :label="t(`healthcare.settings.fields.${name}.label`)" :error="fieldError(name)">
          <template #help>
            <span class="block">{{ t(`healthcare.settings.fields.${name}.help`, bounds(name)) }}</span>
            <span v-if="rootOnly(name)" class="block font-medium" data-testid="healthcare-root-only">{{ t('healthcare.settings.rootOnly') }}</span>
          </template>
          <USelect
            v-if="isChoice(name)" :model-value="draft[name] as string" class="w-full" :items="choices(name)" :disabled="locked || rootOnly(name)"
            :data-testid="`healthcare-${name}`" @update:model-value="value => set(name, value)"
          />
          <UInputNumber
            v-else-if="isNumber(name)" :model-value="draft[name] as number | undefined" class="w-full" :min="settings.options[name].min" :max="settings.options[name].max" :step="1" :disabled="locked"
            :data-testid="`healthcare-${name}`" @update:model-value="value => set(name, value)"
          />
          <UInput
            v-else :model-value="draft[name] as string" class="w-full" dir="ltr" :maxlength="settings.options.file_number_prefix.max_length" :disabled="locked"
            :data-testid="`healthcare-${name}`" @update:model-value="value => set(name, value)"
          />
        </UFormField>
      </div>
      <template v-else-if="block === 'switches'">
        <SharedSettingRow v-for="name in switches" :key="name" :label="t(`healthcare.settings.fields.${name}.label`)" :description="t(`healthcare.settings.fields.${name}.help`)">
          <UFormField :name="name" :error="fieldError(name)">
            <USwitch
              :model-value="draft[name] as boolean" :disabled="locked" :aria-label="t(`healthcare.settings.fields.${name}.label`)" :aria-description="t(`healthcare.settings.fields.${name}.help`)"
              :data-testid="`healthcare-${name}`" @update:model-value="value => set(name, value)"
            />
          </UFormField>
        </SharedSettingRow>
      </template>
    </template>
  </SharedSettingsCard>
</template>

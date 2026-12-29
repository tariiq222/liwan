import type { Meta, StoryObj } from '@storybook/vue3-vite'
import { http, HttpResponse } from 'msw'
import { HealthcareSettingsSchema, type HealthcareSettings } from '@liwan/contracts'
import { computed } from 'vue'
import HealthcareSettingsForm from '../../app/components/healthcare/SettingsForm.vue'
import { useHealthcareSettings } from '../../app/composables/healthcare/useHealthcareSettings'
import { storyContext } from '../support/context'

const values: HealthcareSettings['values'] = {
  patient_sharing: 'establishment', file_number_prefix: 'P', identity_required: 'optional', record_visibility: 'care_team',
  break_glass: true, confidential_presence: 'hidden', walk_in_encounters: true, finish_requires_signed_note: true,
  finish_requires_diagnosis: false, unsigned_note_reminder_hours: 24, visiting_note_policy: 'supervisor_signature',
  expired_license_policy: 'warn', prescription_valid_days: 30, clinical_retention_years: 10,
}
const settings = HealthcareSettingsSchema.parse({
  values, defaults: values, revision: 0,
  options: {
    patient_sharing: ['establishment', 'branch'], identity_required: ['required', 'optional'],
    record_visibility: ['care_team', 'specialty', 'company'], confidential_presence: ['hidden', 'shown'],
    visiting_note_policy: ['supervisor_signature', 'account_required'], expired_license_policy: ['warn', 'blocked'],
    unsigned_note_reminder_hours: { min: 0, max: 720 }, prescription_valid_days: { min: 1, max: 365 },
    clinical_retention_years: { min: 1, max: 50 }, file_number_prefix: { pattern: '[A-Z0-9]{1,10}', max_length: 10 },
  },
})

const meta = {
  title: 'Healthcare/HealthcareSettingsForm', component: HealthcareSettingsForm,
  parameters: { layout: 'padded', a11y: { test: 'error' }, ...storyContext('apps/web/app/pages/settings/apps/healthcare/index.vue:48') },
  render: args => ({
    components: { HealthcareSettingsForm },
    setup() {
      const query = useHealthcareSettings(true)
      const current = computed(() => query.data.value ?? args.settings)
      return { args, current }
    },
    template: '<div class="max-w-3xl"><HealthcareSettingsForm v-bind="args" :settings="current" /></div>',
  }),
} satisfies Meta<typeof HealthcareSettingsForm>
export default meta
type Story = StoryObj<typeof meta>

function serve(refusal?: { status: number; code: string; field?: string }) {
  let current = settings
  return { msw: { handlers: { settings: [
    http.get('/api/v1/healthcare/settings', () => HttpResponse.json(current)),
    http.patch('/api/v1/healthcare/settings', async ({ request }) => {
      if (refusal) return HttpResponse.json({ ...refusal, message: refusal.code }, { status: refusal.status })
      const body = await request.json() as { values: Partial<HealthcareSettings['values']> }
      current = { ...current, values: { ...current.values, ...body.values }, revision: current.revision + 1 }
      return HttpResponse.json(current)
    }),
  ] } } }
}

const args = { settings, canEdit: true, inRootCompany: true, reload: async () => settings }
export const PatientFile: Story = { args: { ...args, section: 'patient-file' }, parameters: serve() }
export const PatientFileInBranch: Story = { args: { ...args, section: 'patient-file', inRootCompany: false }, parameters: serve() }
export const Confidentiality: Story = { args: { ...args, section: 'confidentiality' }, parameters: serve() }
export const Encounters: Story = { args: { ...args, section: 'encounters' }, parameters: serve() }
export const ViewOnly: Story = { args: { ...args, section: 'encounters', canEdit: false }, parameters: serve() }
export const Practitioners: Story = { args: { ...args, section: 'practitioners' }, parameters: serve() }
export const Prescriptions: Story = { args: { ...args, section: 'prescriptions' }, parameters: serve() }
export const Conflict: Story = { args: { ...args, section: 'practitioners' }, parameters: serve({ status: 409, code: 'conflict' }) }
export const FieldRefused: Story = { args: { ...args, section: 'prescriptions' }, parameters: serve({ status: 422, code: 'invalid', field: 'prescription_valid_days' }) }

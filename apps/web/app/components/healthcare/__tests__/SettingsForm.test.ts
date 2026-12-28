import { resolve } from 'node:path'
import * as Vue from 'vue'
import { HealthcareSettingsValuesSchema, type HealthcareSettings } from '@liwan/contracts'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '@liwan/ui/test/helpers/hostRenderer'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'
import { ApiError } from '../../../composables/useApi'
import { HEALTHCARE_SETTINGS_SECTIONS, type HealthcareSettingsSection } from '../settingsFields'

const values: HealthcareSettings['values'] = {
  patient_sharing: 'establishment', file_number_prefix: 'P', identity_required: 'optional', record_visibility: 'care_team',
  break_glass: true, confidential_presence: 'hidden', walk_in_encounters: true, finish_requires_signed_note: true,
  finish_requires_diagnosis: false, unsigned_note_reminder_hours: 24, visiting_note_policy: 'supervisor_signature',
  expired_license_policy: 'warn', prescription_valid_days: 30, clinical_retention_years: 10,
}
const settings: HealthcareSettings = {
  values, defaults: values, revision: 4,
  options: {
    patient_sharing: ['establishment', 'branch'], identity_required: ['required', 'optional'],
    record_visibility: ['care_team', 'specialty', 'company'], confidential_presence: ['hidden', 'shown'],
    visiting_note_policy: ['supervisor_signature', 'account_required'], expired_license_policy: ['warn', 'blocked'],
    unsigned_note_reminder_hours: { min: 0, max: 720 }, prescription_valid_days: { min: 1, max: 365 },
    clinical_retention_years: { min: 1, max: 50 }, file_number_prefix: { pattern: '[A-Z0-9]{1,10}', max_length: 10 },
  },
}

const t = vi.fn((key: string, _params?: Record<string, number>) => key)
vi.stubGlobal('useI18n', () => ({ t }))

const card = Vue.defineComponent({
  inheritAttrs: false,
  props: ['id', 'dirty', 'canEdit', 'message', 'conflict'],
  emits: ['save', 'reload'],
  setup: (props, { emit, slots }) => () => Vue.h('section', { 'data-card': props.id, 'data-dirty': props.dirty, 'data-conflict': props.conflict }, [
    Vue.h('button', { 'data-save': true, onClick: () => emit('save') }), Vue.h('button', { 'data-reload': true, onClick: () => emit('reload') }), Vue.h('p', { 'data-message': props.message }), slots.default?.(),
  ]),
})
const field = Vue.defineComponent({
  props: ['name', 'error'],
  setup: (props, { slots }) => () => Vue.h('div', { 'data-field': props.name, 'data-error': props.error }, [slots.default?.(), slots.help?.()]),
})
const control = Vue.defineComponent({
  inheritAttrs: false,
  props: ['modelValue', 'disabled', 'items'],
  emits: ['update:modelValue'],
  setup: (props, { attrs, emit }) => () => Vue.h('input', {
    'data-testid': attrs['data-testid'], value: props.modelValue, disabled: props.disabled, items: props.items,
    onInput: (value: unknown) => emit('update:modelValue', value),
  }),
})
const row = Vue.defineComponent({ inheritAttrs: false, setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) })
const stubs = { ...DEFAULT_STUBS, SharedSettingsCard: card, SharedSettingRow: row, UFormField: field, USelect: control, UInput: control, UInputNumber: control, USwitch: control }
const settle = async () => { await new Promise(resolve => setTimeout(resolve)); await Vue.nextTick() }

function mount(section: HealthcareSettingsSection, options: { canEdit?: boolean; inRootCompany?: boolean; refusal?: ApiError; current?: HealthcareSettings } = {}) {
  const source = Vue.ref(settings)
  const update = vi.fn(async (body: { revision: number; values: Record<string, unknown> }) => {
    if (options.refusal) throw options.refusal
    // The answer replaces the cached settings, as the real mutation does.
    source.value = { ...source.value, values: { ...source.value.values, ...body.values }, revision: body.revision + 1 } as HealthcareSettings
    return source.value
  })
  const reload = vi.fn(async () => {
    if (options.current) source.value = options.current
    return source.value
  })
  const component = loadShared(resolve(import.meta.dirname, '../SettingsForm.vue'), {
    globals: { useI18n: () => ({ t }), useHydrated: () => Vue.ref(true) },
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/healthcare/useHealthcareSettings': { useUpdateHealthcareSettings: () => ({ mutateAsync: update }) },
      '@/composables/settings/useSettingsForm': { useSettingsForm },
      './settingsFields': { HEALTHCARE_SETTINGS_SECTIONS },
    },
  })
  const app = hostRenderer.createApp({ render: () => Vue.h(component, {
    section, settings: source.value, canEdit: options.canEdit ?? true, inRootCompany: options.inRootCompany ?? true, reload,
  }) })
  for (const [name, stub] of Object.entries(stubs)) app.component(name, stub)
  const root = createHostNode(); app.mount(root)
  const node = (match: (props: HostNode['props']) => boolean) => findNode(root, n => match(n.props))
  const input = (name: string) => node(props => props['data-testid'] === `healthcare-${name}`)!
  return {
    app, update, input,
    error: (name: string) => node(props => props['data-field'] === name)!.props['data-error'],
    card: () => node(props => props['data-card'] === section)!,
    message: () => node(props => props['data-message'] !== undefined)!.props['data-message'],
    set: async (name: string, value: unknown) => { (input(name).props.onInput as (value: unknown) => void)(value); await settle() },
    save: async () => { (node(props => props['data-save'] === true)!.props.onClick as () => void)(); await settle() },
    reload: async () => { (node(props => props['data-reload'] === true)!.props.onClick as () => void)(); await settle() },
    node,
  }
}

describe('healthcare settings card', () => {
  it('gives every setting of the contract to exactly one card', () => {
    expect(Object.values(HEALTHCARE_SETTINGS_SECTIONS).flat().sort()).toEqual(Object.keys(HealthcareSettingsValuesSchema.shape).sort())
  })

  it('offers the choices the response lists', () => {
    const view = mount('confidentiality')
    expect((view.input('record_visibility').props.items as { value: string }[]).map(item => item.value)).toEqual(['care_team', 'specialty', 'company'])
    view.app.unmount()
  })

  it('sends only the changed settings with the revision it read', async () => {
    const view = mount('encounters')
    await view.set('unsigned_note_reminder_hours', 0)
    await view.set('finish_requires_diagnosis', true)
    await view.save()
    expect(view.update).toHaveBeenCalledWith({ revision: 4, values: { finish_requires_diagnosis: true, unsigned_note_reminder_hours: 0 } })
    view.app.unmount()
  })

  it.each([
    ['patient-file', 'file_number_prefix', 'p-1', 'healthcare.settings.errors.prefix'],
    ['patient-file', 'file_number_prefix', 'ABCDEFGHIJK', 'healthcare.settings.errors.prefix'],
    ['prescriptions', 'prescription_valid_days', 366, 'healthcare.settings.errors.range'],
    ['encounters', 'unsigned_note_reminder_hours', null, 'healthcare.settings.errors.range'],
  ] as const)('tells an invalid value of %s.%s at its field and sends nothing', async (section, name, value, text) => {
    const view = mount(section)
    await view.set(name, value)
    expect(view.error(name)).toBe(text)
    await view.save()
    expect(view.update).not.toHaveBeenCalled()
    expect(view.message()).toBe(text)
    view.app.unmount()
  })

  it('puts a 422 on the field the server names, until its value changes', async () => {
    const view = mount('prescriptions', { refusal: new ApiError(422, 'invalid', 'raw', 'prescription_valid_days') })
    await view.set('prescription_valid_days', 60)
    await view.save()
    expect(view.error('prescription_valid_days')).toBe('healthcare.settings.errors.range')
    expect(view.message()).toBe('healthcare.settings.errors.range')
    await view.set('prescription_valid_days', 45)
    expect(view.error('prescription_valid_days')).toBeUndefined()
    view.app.unmount()
  })

  it('tells the root-company refusal at the patient sharing field', async () => {
    const view = mount('patient-file', { refusal: new ApiError(403, 'forbidden', 'raw', 'patient_sharing') })
    await view.set('patient_sharing', 'branch')
    await view.save()
    expect(view.error('patient_sharing')).toBe('healthcare.settings.rootOnly')
    view.app.unmount()
  })

  it('locks on a stale revision', async () => {
    const view = mount('practitioners', { refusal: new ApiError(409, 'conflict', 'raw') })
    await view.set('expired_license_policy', 'blocked')
    await view.save()
    expect(view.card().props['data-conflict']).toBe(true)
    expect(view.message()).toBe('app.settingsConflict')
    expect(view.input('expired_license_policy').props.disabled).toBe(true)
    view.app.unmount()
  })

  it('loads the current values after a stale revision and unlocks the card', async () => {
    const current = { ...settings, values: { ...values, visiting_note_policy: 'account_required' as const }, revision: 9 }
    const view = mount('practitioners', { refusal: new ApiError(409, 'conflict', 'raw'), current })
    await view.set('expired_license_policy', 'blocked')
    await view.save()
    await view.reload()
    expect(view.input('visiting_note_policy').props.value).toBe('account_required')
    expect(view.input('expired_license_policy').props.value).toBe('warn')
    expect(view.input('expired_license_policy').props.disabled).toBe(false)
    expect(view.card().props['data-conflict']).toBe(false)
    expect(view.message()).toBe('')
    view.app.unmount()
  })

  it('sends the next save with the revision the previous one returned', async () => {
    const view = mount('prescriptions')
    await view.set('prescription_valid_days', 60)
    await view.save()
    await view.set('clinical_retention_years', 20)
    await view.save()
    expect(view.update.mock.calls.map(([body]) => body)).toEqual([
      { revision: 4, values: { prescription_valid_days: 60 } },
      { revision: 5, values: { clinical_retention_years: 20 } },
    ])
    view.app.unmount()
  })

  it('tells a refusal that names no field in the card', async () => {
    const view = mount('prescriptions', { refusal: new ApiError(403, 'forbidden', 'raw') })
    await view.set('prescription_valid_days', 60)
    await view.save()
    expect(view.message()).toBe('errors.forbidden')
    expect(view.error('prescription_valid_days')).toBeUndefined()
    view.app.unmount()
  })

  it('names the limits of the response in the help texts', () => {
    const prefix = mount('patient-file')
    const days = mount('prescriptions')
    expect(t).toHaveBeenCalledWith('healthcare.settings.fields.file_number_prefix.help', { max: 10 })
    expect(t).toHaveBeenCalledWith('healthcare.settings.fields.prescription_valid_days.help', { min: 1, max: 365 })
    expect(t).toHaveBeenCalledWith('healthcare.settings.fields.clinical_retention_years.help', { min: 1, max: 50 })
    prefix.app.unmount(); days.app.unmount()
  })

  it('keeps patient sharing read-only in a branch and says where it is changed', () => {
    const view = mount('patient-file', { inRootCompany: false })
    expect(view.input('patient_sharing').props.disabled).toBe(true)
    expect(view.input('file_number_prefix').props.disabled).toBe(false)
    expect(view.node(props => props['data-testid'] === 'healthcare-root-only')).toBeDefined()
    view.app.unmount()
  })

  it('disables every control without the settings capability', () => {
    for (const [section, names] of Object.entries(HEALTHCARE_SETTINGS_SECTIONS)) {
      const view = mount(section as HealthcareSettingsSection, { canEdit: false })
      for (const name of names) expect(view.input(name).props.disabled, name).toBe(true)
      view.app.unmount()
    }
  })
})

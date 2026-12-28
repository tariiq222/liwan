import { QueryClient, VueQueryPlugin } from '@tanstack/vue-query'
import * as Vue from 'vue'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { createHostNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'
import { useHealthcareSettings, useUpdateHealthcareSettings } from '../useHealthcareSettings'

const values = {
  patient_sharing: 'establishment', file_number_prefix: 'P', identity_required: 'optional', record_visibility: 'care_team',
  break_glass: true, confidential_presence: 'hidden', walk_in_encounters: true, finish_requires_signed_note: true,
  finish_requires_diagnosis: false, unsigned_note_reminder_hours: 24, visiting_note_policy: 'supervisor_signature',
  expired_license_policy: 'warn', prescription_valid_days: 30, clinical_retention_years: 10,
}
const options = {
  patient_sharing: [], identity_required: [], record_visibility: [], confidential_presence: [], visiting_note_policy: [], expired_license_policy: [],
  unsigned_note_reminder_hours: { min: 0, max: 720 }, prescription_valid_days: { min: 1, max: 365 },
  clinical_retention_years: { min: 1, max: 50 }, file_number_prefix: { pattern: '[A-Z0-9]{1,10}', max_length: 10 },
}
const answer = (revision: number) => ({ values, defaults: values, options, revision })

afterEach(() => vi.unstubAllGlobals())
const settle = () => new Promise(resolve => setTimeout(resolve))

describe('healthcare settings data', () => {
  it('reads per user and company and puts the saved answer in place of the cache', async () => {
    const me = Vue.ref({ id: 1, company: { id: 10 } })
    const $api = vi.fn(async (_path: string, request: { method?: string }) => answer(request.method === 'PATCH' ? 1 : 0))
    vi.stubGlobal('useMe', () => ({ me }))
    vi.stubGlobal('useApi', () => ({ $api }))
    let query!: ReturnType<typeof useHealthcareSettings>
    let update!: ReturnType<typeof useUpdateHealthcareSettings>
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const app = hostRenderer.createApp(Vue.defineComponent({ setup() { query = useHealthcareSettings(true); update = useUpdateHealthcareSettings(); return () => null } }))
    app.use(VueQueryPlugin, { queryClient: client })
    app.mount(createHostNode())
    await settle()
    expect(query.data.value?.revision).toBe(0)
    await update.mutateAsync({ revision: 0, values: { break_glass: false } })
    expect(client.getQueryData(['healthcare', 'settings', 1, 10])).toMatchObject({ revision: 1 })
    expect($api.mock.calls.filter(([, request]) => request.method === 'PATCH')).toHaveLength(1)
    me.value = { id: 1, company: { id: 11 } }
    await settle()
    expect($api).toHaveBeenCalledTimes(3)
    app.unmount(); client.clear()
  })
})

import { describe, expect, it, vi } from 'vitest'
import { ref, nextTick } from 'vue'
import { InboxChannelCreateSchema, InboxMetaPhoneNumberIdSchema, InboxTwilioPhoneNumberSchema } from '@liwan/contracts'
import { channelKindLabelKey } from '../../../composables/inbox/inboxChannelKind'
import { connectionOptionLabel, resetChannelConnection, selectableAccounts } from '../../../composables/inbox/inboxChannelConnection'
import { mountScript } from './scriptHarness'

function mountForm(teamOn = true) {
  const create = vi.fn(async (payload: unknown) => payload)
  const mounted = mountScript(new URL('../InboxChannelForm.vue', import.meta.url), {
    InboxMetaLinkFields: {},
    InboxChannelCreateSchema, InboxMetaPhoneNumberIdSchema, InboxTwilioPhoneNumberSchema,
    channelKindLabelKey, connectionOptionLabel, resetChannelConnection, selectableAccounts,
    useCreateInboxChannel: () => ({ mutateAsync: create, isPending: ref(false) }),
    useInboxDepartments: () => ({ data: ref({ items: [] }) }),
    useInboxTeamWritable: () => ref(teamOn),
    useInboxChannelAccounts: () => ({ data: ref({ items: [
      { id: 1, provider: 'meta', state: 'connected', label: 'Meta' },
      { id: 2, provider: 'twilio', state: 'connected', label: 'Twilio' },
    ] }) }),
  }, { kinds: ['whatsapp', 'tiktok'], backTo: '/settings/apps/inbox' })
  return { ...mounted, create }
}

describe('InboxChannelForm', () => {
  it('defaults to Meta, clears its number when switching, and sends the Twilio account with an optional Meta pair', async () => {
    const { create, state, stop } = mountForm()
    state.form.name = 'Customer support'
    state.form.phone_number_id = '100000000001'
    expect(state.form.connection).toBe('1')

    state.whatsappProvider = 'twilio'
    await nextTick()
    expect(state.form.connection).toBe('2')
    expect(state.form.phone_number_id).toBe('')
    state.form.phone_number_id = '100000000001'
    await state.submit()
    expect(create).not.toHaveBeenCalled()

    state.form.phone_number_id = '+966500000000'
    state.form.meta_connection_id = '1'
    await state.submit()
    expect(create).not.toHaveBeenCalled()

    state.form.meta_phone_number_id = '100000000001'
    await state.submit()
    expect(create).toHaveBeenCalledWith({
      name: 'Customer support', kind: 'whatsapp', connection_id: 2, department_id: null,
      phone_number_id: '+966500000000', meta_connection_id: 1, meta_phone_number_id: '100000000001',
    })

    state.whatsappProvider = 'meta'
    await nextTick()
    expect(state.form.connection).toBe('1')
    expect(state.form.meta_connection_id).toBe('none')
    expect(state.form.meta_phone_number_id).toBe('')
    stop()
  })

  it('sends no department while the team module is off', async () => {
    const { create, state, stop } = mountForm(false)
    state.form.name = 'Customer support'
    state.form.phone_number_id = '100000000001'
    await state.submit()
    expect(create).toHaveBeenCalledWith({ name: 'Customer support', kind: 'whatsapp', connection_id: 1, phone_number_id: '100000000001' })
    stop()
  })
})

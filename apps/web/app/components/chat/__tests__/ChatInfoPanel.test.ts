import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { load } from '../../../pages/documents/__tests__/helpers'
import { nextListOffset } from '../../../utils/chatState'

const query = (data: unknown, extra: Record<string, unknown> = {}) => ({ data: Vue.ref(data), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn(), ...extra })

async function open(options: { members?: ReturnType<typeof query>; attachments?: ReturnType<typeof query>; q?: string; canRemove?: boolean; writable?: boolean; memberCount?: number } = {}) {
  const removeMember = vi.fn().mockResolvedValue({})
  const members = options.members ?? query({ items: [{ id: 7, name: 'Sara', im_status: null }], total: 1 })
  const attachments = options.attachments ?? query({ items: [], total: 0 })
  const addMembers = vi.fn().mockResolvedValue({})
  const bindings = {
    useRoute: () => ({ query: {} }), useSsrQuerySeed: () => {}, avatarProps: () => ({}), ChatAttachment: {},
    CHAT_PAGE_SIZE: 50, nextListOffset, parseChatListRoute: () => ({ q: '', filter: 'all', offset: 0 }), serializeChatListRoute: () => ({}),
    useChatConversation: () => query({ id: 3, type: 'group', name: 'G', can_manage: true, can_remove_members: options.canRemove ?? false, member_count: options.memberCount ?? 3 }),
    useMe: () => ({ me: Vue.ref({ id: 1 }) }), useRemoveChatMember: () => ({ mutateAsync: removeMember }),
    useChatWritable: () => Vue.computed(() => options.writable ?? true),
    useChatMembers: () => members, useChatAttachments: () => attachments,
    ChatRecipientPicker: {},
    usePatchConversation: () => ({ mutateAsync: vi.fn() }), useAddChatMembers: () => ({ mutateAsync: addMembers }), useLeaveConversation: () => ({ mutateAsync: vi.fn() }),
  }
  const view = await load('app/components/chat/ChatInfoPanel.vue', { conversationId: 3 }, true, { bindings })
  return { view, members, attachments, removeMember, addMembers }
}

describe('ChatInfoPanel', () => {
  it('keeps current members out of the picker and adds the chosen person', async () => {
    const { view, addMembers } = await open()
    const picker = (await view.rendered()).find(node => node.name === 'ChatRecipientPicker')!
    expect(picker.props['exclude-ids']).toEqual([7])
    picker.props['onUpdate:selected']([{ id: 9, name: 'Mona' }])
    await Vue.nextTick()
    expect(addMembers).toHaveBeenCalledWith({ user_ids: [9] })
    view.stop()
  })

  it('shows loading and error states instead of the empty text for members and files', async () => {
    const failure = new Error('boom')
    const members = query(undefined, { isLoading: Vue.ref(true) })
    const attachments = query(undefined, { error: Vue.ref(failure) })
    const { view } = await open({ members, attachments })
    const states = (await view.rendered()).filter(node => node.name === 'SharedPageState')
    expect(states[0]?.props.loading).toBe(true)
    expect(states[1]?.props.error).toBe(failure)
    states[1]?.props.onRetry()
    expect(attachments.refetch).toHaveBeenCalled()
    view.stop()
  })

  it('hides the leave button in a two-member group but keeps it for larger groups', async () => {
    const small = await open({ memberCount: 2 })
    expect(small.view.state.canLeave.value).toBe(false)
    small.view.stop()
    const large = await open({ memberCount: 3 })
    expect(large.view.state.canLeave.value).toBe(true)
    large.view.stop()
  })

  it('lets only the group creator remove other members, after an inline confirm', async () => {
    const plain = await open()
    expect(plain.view.state.canRemoveMember(7)).toBe(false)
    plain.view.stop()

    const { view, removeMember } = await open({ canRemove: true })
    expect(view.state.canRemoveMember(1)).toBe(false)
    expect(view.state.canRemoveMember(7)).toBe(true)
    view.state.removingId.value = 7
    await view.state.confirmRemove(7)
    expect(removeMember).toHaveBeenCalledWith(7)
    expect(view.state.removingId.value).toBeNull()
    view.stop()
  })

  it('steps back to the last existing member page when a removal empties the current one', async () => {
    const members = query({ items: [{ id: 7, name: 'Sara', im_status: null }], total: 51 })
    const { view } = await open({ members, canRemove: true })
    view.state.memberOffset.value = 50
    members.data.value = { items: [], total: 50 }
    await Vue.nextTick()
    expect(view.state.memberOffset.value).toBe(0)
    view.stop()
  })

  it('labels the notifications select as the default when the member chose no mode', async () => {
    const { view } = await open()
    const select = (await view.rendered()).find(node => node.name === 'USelect')!
    expect(select.props['model-value']).toBeUndefined()
    expect(select.props.placeholder).toBe('chat.notificationsDefault')
    view.stop()
  })

  it('offers no rename, no add, no remove and no leave to a read-only tenant', async () => {
    const { view } = await open({ canRemove: true, writable: false })
    expect(view.state.canManage.value).toBe(false)
    expect(view.state.canRemoveMember(7)).toBe(false)
    expect(view.state.canLeave.value).toBe(false)
    view.stop()
  })
})

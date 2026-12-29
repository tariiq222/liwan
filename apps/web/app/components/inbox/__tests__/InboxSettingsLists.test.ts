import { readFileSync } from 'node:fs'
import { InboxCannedReplyWriteSchema, type InboxCannedReply, type InboxTag } from '@liwan/contracts'
import { returnToQuery, safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { committedName } from '@liwan/ui/app/utils/settingsListName'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { saveErrorMessage } from '../../../utils/formFeedback'
import { mountScript } from './scriptHarness'

const tagsFile = new URL('../InboxTagsSection.vue', import.meta.url)
const tagCreateFile = new URL('../InboxTagCreate.vue', import.meta.url)
const cannedFile = new URL('../InboxCannedRepliesSection.vue', import.meta.url)
const cannedFormFile = new URL('../InboxCannedReplyForm.vue', import.meta.url)
const cannedEditPageFile = new URL('../../../pages/inbox/canned-replies/[id]/edit.vue', import.meta.url)
const inboxSettingsPageFile = new URL('../../../pages/settings/apps/inbox.vue', import.meta.url)

describe('InboxTagsSection', () => {
  it('uses SharedSettingsList with inline rename, the shared add field and no toast or custom form', () => {
    const source = readFileSync(tagsFile, 'utf8')
    expect(source).toContain('<SharedSettingsList')
    expect(source).toContain('<InboxTagCreate')
    expect(source).toContain('<SharedInlineConfirm')
    expect(source).toContain('committedName')
    expect(source).not.toContain('useToast')
    expect(source).not.toContain('<form')
  })

  it('renames, restores empty renames, surfaces errors in-card and deletes on confirmation', async () => {
    const tags: InboxTag[] = [{ id: 1, name: 'شكوى' }]
    const save = vi.fn().mockResolvedValue({ id: 2, name: 'حجز' })
    const remove = vi.fn().mockResolvedValue(undefined)
    const { state, stop } = mountScript(tagsFile, {
      InboxTagCreate: {},
      committedName,
      saveErrorMessage,
      useInboxTags: () => ({ data: Vue.ref({ items: tags, total: tags.length }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useSaveInboxTag: () => ({ mutateAsync: save }),
      useDeleteInboxTag: () => ({ mutateAsync: remove, isPending: Vue.ref(false) }),
    }, {})

    try {
      // Emptying a row restores its stored name and sends no write.
      const emptyInput = { value: '   ' } as HTMLInputElement
      await state.commitRename(tags[0]!, { target: emptyInput } as unknown as Event)
      expect(emptyInput.value).toBe('شكوى')
      expect(save).not.toHaveBeenCalled()

      // A changed name patches the tag; a failure restores the input and sets errorMessage.
      save.mockRejectedValueOnce(new ApiError(422, 'invalid', 'duplicate tag'))
      const renameInput = { value: 'متابعة' } as HTMLInputElement
      await state.commitRename(tags[0]!, { target: renameInput } as unknown as Event)
      expect(save).toHaveBeenLastCalledWith({ id: 1, body: { name: 'متابعة' } })
      expect(renameInput.value).toBe('شكوى')
      expect(state.errorMessage).toBe('duplicate tag')

      // Delete runs only after inline confirmation is opened and confirmed.
      state.deleting = tags[0]!
      await state.confirmDelete()
      expect(remove).toHaveBeenCalledWith(1)
      expect(state.deleting).toBeNull()
      expect(state.errorMessage).toBe('')
    } finally {
      stop()
    }
  })

  it('adds a tag by its name, says when it is busy, and keeps the name of a refused one', async () => {
    const save = vi.fn().mockResolvedValue({ id: 2, name: 'حجز' })
    const { state, emitted, stop } = mountScript(tagCreateFile, { saveErrorMessage, useSaveInboxTag: () => ({ mutateAsync: save }) }, { placeholder: 'وسم', pending: false })
    try {
      state.name = '   '
      await state.create()
      expect(save).not.toHaveBeenCalled()

      state.name = '  حجز  '
      const adding = state.create()
      expect(state.locked).toBe(true)
      await adding
      expect(save).toHaveBeenCalledWith({ body: { name: 'حجز' } })
      expect(emitted).toEqual([['update:pending', true], ['created', { id: 2, name: 'حجز' }], ['update:pending', false]])
      expect(state.name).toBe('')

      save.mockRejectedValueOnce(new ApiError(422, 'invalid', 'duplicate tag'))
      state.name = 'حجز'
      await state.create()
      expect([state.name, state.errorMessage, state.locked]).toEqual(['حجز', 'duplicate tag', false])

      // The Enter that ends an Arabic or Asian composition is not a wish to add.
      const composing = { isComposing: true, preventDefault: vi.fn() }
      state.onEnter(composing)
      expect(composing.preventDefault).not.toHaveBeenCalled()
      expect(save).toHaveBeenCalledTimes(2)
    } finally {
      stop()
    }
  })

  it('locks other row mutations while a tag rename is in flight so busyId cannot be clobbered', async () => {
    const tags: InboxTag[] = [{ id: 1, name: 'شكوى' }, { id: 2, name: 'متابعة' }]
    let resolveFirst!: (value: InboxTag) => void
    const save = vi.fn().mockImplementationOnce(() => new Promise<InboxTag>((resolve) => { resolveFirst = resolve }))
    const remove = vi.fn().mockResolvedValue(undefined)
    const { state, stop } = mountScript(tagsFile, {
      InboxTagCreate: {},
      committedName,
      saveErrorMessage,
      useInboxTags: () => ({ data: Vue.ref({ items: tags, total: tags.length }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useSaveInboxTag: () => ({ mutateAsync: save }),
      useDeleteInboxTag: () => ({ mutateAsync: remove, isPending: Vue.ref(false) }),
    }, {})

    try {
      const firstRename = state.commitRename(tags[0]!, { target: { value: 'استفسار' } } as unknown as Event)
      expect(state.busyId).toBe(1)
      expect(state.locked).toBe(true)

      await state.commitRename(tags[1]!, { target: { value: 'آخر' } } as unknown as Event)
      expect(save).toHaveBeenCalledTimes(1)
      expect(state.busyId).toBe(1)

      state.deleting = tags[1]!
      await state.confirmDelete()
      expect(remove).not.toHaveBeenCalled()
      expect(state.busyId).toBe(1)

      resolveFirst({ id: 1, name: 'استفسار' })
      await firstRename
      expect(state.busyId).toBeNull()
      expect(state.locked).toBe(false)
    } finally {
      stop()
    }
  })
})

describe('InboxCannedRepliesSection', () => {
  it('has no inline form or toast and links create/edit through routes with SharedRowActions and SharedInlineConfirm', () => {
    const cannedSource = readFileSync(cannedFile, 'utf8')
    expect(cannedSource).not.toContain('<form')
    expect(cannedSource).not.toContain('useToast')
    expect(cannedSource).toContain('/inbox/canned-replies/new')
    expect(cannedSource).toContain('/inbox/canned-replies/${reply.id}/edit')
    expect(cannedSource).toContain('<SharedRowActions')
    expect(cannedSource).toContain('<SharedInlineConfirm')
  })

  it('builds edit and delete row actions with returnTo and surfaces delete errors in-card', async () => {
    const reply: InboxCannedReply = { id: 9, shortcut: 'welcome', body: 'مرحبًا بك' }
    const removeReply = vi.fn().mockRejectedValueOnce(new ApiError(409, 'conflict', 'in use')).mockResolvedValueOnce(undefined)
    const cannedMount = mountScript(cannedFile, {
      returnToQuery,
      saveErrorMessage,
      useRoute: () => ({ fullPath: '/inbox/canned-replies' }),
      useInboxCannedReplies: () => ({ data: Vue.ref({ items: [reply], total: 1 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useDeleteInboxCannedReply: () => ({ mutateAsync: removeReply, isPending: Vue.ref(false) }),
    }, {})

    try {
      const replyActions = cannedMount.state.rowActions(reply)
      expect(replyActions[0]?.to).toEqual({
        path: '/inbox/canned-replies/9/edit',
        query: { returnTo: '/inbox/canned-replies' },
      })
      expect(replyActions[1]?.destructive).toBe(true)
      replyActions[1]?.onSelect?.()
      await cannedMount.state.confirmDelete()
      expect(cannedMount.state.deleteError).toBe('in use')
      await cannedMount.state.confirmDelete()
      expect(removeReply).toHaveBeenCalledWith(9)
      expect(cannedMount.state.deleting).toBeNull()
    } finally {
      cannedMount.stop()
    }
  })
})

describe('InboxCannedReplyForm', () => {
  it('uses SharedUnsavedChanges and SharedFormActions without toasts', () => {
    const source = readFileSync(cannedFormFile, 'utf8')
    expect(source).toContain('<SharedUnsavedChanges :dirty="dirty"')
    expect(source).toContain('<SharedFormActions>')
    expect(source).not.toContain('useToast')
  })

  it('InboxCannedReplyForm strips a leading slash, validates, and surfaces server failures', async () => {
    const save = vi.fn().mockRejectedValueOnce(new ApiError(422, 'invalid', 'shortcut taken')).mockResolvedValueOnce({ id: 9, shortcut: 'hi', body: 'أهلًا' })
    const { state, emitted, stop } = mountScript(cannedFormFile, {
      InboxCannedReplyWriteSchema,
      saveErrorMessage,
      useSaveInboxCannedReply: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    }, { reply: { id: 9, shortcut: 'old', body: 'قديم' } })

    try {
      expect(state.dirty).toBe(false)
      state.shortcut = ' /hi '
      state.body = ' أهلًا '
      expect(state.dirty).toBe(true)

      await state.submit()
      expect(state.failure).toBeInstanceOf(ApiError)
      expect(emitted).toEqual([])
      expect(state.dirty).toBe(true)

      await state.submit()
      expect(save).toHaveBeenLastCalledWith({ id: 9, body: { shortcut: 'hi', body: 'أهلًا' } })
      expect(state.dirty).toBe(false)
      expect(emitted).toContainEqual(['done', undefined])
    } finally {
      stop()
    }
  })
})

describe('inbox settings page shell', () => {
  const domainStub = (pages: string[]) => ({
    title: Vue.computed(() => pages.length > 1 ? 'settings.domains.customer-support.title' : 'inbox.title'),
    description: Vue.computed(() => 'settings.domains.customer-support.description'),
    hasPage: (id: string) => pages.includes(id),
    pageTarget: (id: string) => `/settings/apps/${id}`,
    buildTabs: (defs: Array<{ id: string; labelKey: string; to: unknown; visible: boolean; active: boolean }>) => {
      const visible = defs.filter(def => def.visible)
      return visible.length < 2 ? [] : visible.map(def => ({ key: `settings-domain-tab-${def.id}`, label: def.labelKey, to: def.to, active: def.active }))
    },
  })

  it('renders SharedForbiddenState when no parts are visible and overlays /new create panels while routing a channel as a sub-page', () => {
    const source = readFileSync(inboxSettingsPageFile, 'utf8')
    expect(source).toContain('<SharedForbiddenState v-if="!parts.length"')
    expect(source).toContain(':to="INBOX_HOURS_STEP"')
    expect(source).toContain(':to="INBOX_TEAMS_STEP"')
    expect(source).toContain('to="/inbox/rules?node=away"')
    expect(source).toContain('<SharedSettingsNavList')
    expect(source).toContain('<SharedSettingsNavRow')
    expect(source).toContain(':variant="domainTabs.length ? \'pill\' : \'underline\'"')

    const route = Vue.reactive({ path: '/settings/apps/inbox' })
    const stub = {}
    const { state, stop } = mountScript(inboxSettingsPageFile, {
      InboxCampaignSettingsCard: stub,
      InboxAgentsSection: stub,
      InboxChannelsSection: stub,
      InboxPolicyCard: stub,
      InboxPresets: stub,
      InboxTagsSection: stub,
      useRoute: () => route,
      useSettingsDomain: () => domainStub(['inbox', 'helpdesk']),
      useSettingsPage: () => ({ parts: Vue.ref([]), shows: () => false, tabItems: Vue.ref([]), activeTab: Vue.ref('basics') }),
      useInboxCampaignsEnabled: () => Vue.ref(false),
      useInboxSettings: () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useInboxCampaignSettings: () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
    }, {})

    try {
      expect(state.domainTabs).toEqual([
        { key: 'settings-domain-tab-inbox', label: 'settings.domains.customer-support.tabs.inbox', to: '/settings/apps/inbox', active: true },
        { key: 'settings-domain-tab-helpdesk', label: 'settings.domains.customer-support.tabs.helpdesk', to: '/settings/apps/helpdesk', active: false },
      ])
      for (const overlaid of ['/settings/apps/inbox', '/settings/apps/inbox/channels/new']) {
        route.path = overlaid
        expect(state.isSubPage, overlaid).toBe(false)
      }
      route.path = '/settings/apps/inbox/channels/4'
      expect(state.isSubPage).toBe(true)
    } finally {
      stop()
    }
  })

  it('collapses domain tabs when helpdesk is not visible to the user', () => {
    const route = Vue.reactive({ path: '/settings/apps/inbox' })
    const stub = {}
    const { state, stop } = mountScript(inboxSettingsPageFile, {
      InboxCampaignSettingsCard: stub,
      InboxAgentsSection: stub,
      InboxChannelsSection: stub,
      InboxPolicyCard: stub,
      InboxPresets: stub,
      InboxTagsSection: stub,
      useRoute: () => route,
      useSettingsDomain: () => domainStub(['inbox']),
      useSettingsPage: () => ({ parts: Vue.ref([{ id: 'policy' }]), shows: () => true, tabItems: Vue.ref([]), activeTab: Vue.ref('basics') }),
      useInboxCampaignsEnabled: () => Vue.ref(false),
      useInboxSettings: () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useInboxCampaignSettings: () => ({ data: Vue.ref(null), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
    }, {})

    try {
      expect(state.domainTabs).toEqual([])
    } finally {
      stop()
    }
  })

  it('gates useInboxCannedReplies on manage capability and valid id in canned-replies/[id]/edit.vue', () => {
    const route = Vue.reactive({ params: { id: 'abc' }, query: {} })
    const allowed = Vue.ref(false)
    const enabledFns: Array<() => boolean> = []
    const { stop } = mountScript(cannedEditPageFile, {
      safeReturnTo,
      InboxCannedReplyForm: {},
      useRoute: () => route,
      useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
      useAccess: () => ({ can: (cap: string) => cap === 'inbox.settings.manage' && allowed.value }),
      useInboxCannedReplies: (enabled?: () => boolean) => {
        if (enabled) enabledFns.push(enabled)
        return { data: Vue.ref(null), isPending: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }
      },
    }, {})

    try {
      expect(enabledFns).toHaveLength(1)
      expect(enabledFns[0]!()).toBe(false)
      route.params.id = '9'
      expect(enabledFns[0]!()).toBe(false)
      allowed.value = true
      expect(enabledFns[0]!()).toBe(true)
      route.params.id = '0'
      expect(enabledFns[0]!()).toBe(false)
    } finally {
      stop()
    }
  })
})

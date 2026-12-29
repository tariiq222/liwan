import { readFileSync } from 'node:fs'
import { InboxCannedReplyWriteSchema, InboxDepartmentWriteSchema, type InboxCannedReply, type InboxDepartment, type InboxTag } from '@liwan/contracts'
import { returnToQuery, safeReturnTo } from '@liwan/ui/app/utils/safeReturnTo'
import { committedName } from '@liwan/ui/app/utils/settingsListName'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { saveErrorMessage } from '../../../utils/formFeedback'
import { mountScript } from './scriptHarness'

const tagsFile = new URL('../InboxTagsSection.vue', import.meta.url)
const tagCreateFile = new URL('../InboxTagCreate.vue', import.meta.url)
const departmentsFile = new URL('../InboxDepartmentsSection.vue', import.meta.url)
const departmentFormFile = new URL('../InboxDepartmentForm.vue', import.meta.url)
const departmentHoursFile = new URL('../InboxDepartmentHours.vue', import.meta.url)
const departmentEditPageFile = new URL('../../../pages/settings/apps/inbox/departments/[id]/edit.vue', import.meta.url)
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

describe('InboxDepartmentsSection and InboxCannedRepliesSection', () => {
  it('have no inline form or toast and link create/edit through routes with SharedRowActions and SharedInlineConfirm', () => {
    const deptSource = readFileSync(departmentsFile, 'utf8')
    expect(deptSource).not.toContain('<form')
    expect(deptSource).not.toContain('useToast')
    expect(deptSource).toContain('/settings/apps/inbox/departments/new')
    expect(deptSource).toContain('/settings/apps/inbox/departments/${department.id}/edit')
    expect(deptSource).toContain('<SharedRowActions')
    expect(deptSource).toContain('<SharedInlineConfirm')

    const cannedSource = readFileSync(cannedFile, 'utf8')
    expect(cannedSource).not.toContain('<form')
    expect(cannedSource).not.toContain('useToast')
    expect(cannedSource).toContain('/inbox/canned-replies/new')
    expect(cannedSource).toContain('/inbox/canned-replies/${reply.id}/edit')
    expect(cannedSource).toContain('<SharedRowActions')
    expect(cannedSource).toContain('<SharedInlineConfirm')
  })

  it('builds edit and delete row actions with returnTo and surfaces delete errors in-card', async () => {
    const department: InboxDepartment = { id: 4, name: 'المبيعات', members: [{ id: 10, name: 'سارة' }], assignment_policy: null }
    const customDepartment: InboxDepartment = { id: 5, name: 'الدعم', members: [], assignment_policy: 'round_robin' }
    const matchingDepartment: InboxDepartment = { id: 6, name: 'الاستقبال', members: [], assignment_policy: 'manual' }
    const removeDept = vi.fn().mockRejectedValueOnce(new ApiError(409, 'conflict', 'in use')).mockResolvedValueOnce(undefined)
    const deptMount = mountScript(departmentsFile, {
      returnToQuery,
      saveErrorMessage,
      useRoute: () => ({ fullPath: '/settings/apps/inbox?tab=basics#departments' }),
      useInboxTeamWritable: () => Vue.ref(true),
      useInboxDepartments: () => ({ data: Vue.ref({ items: [department, customDepartment, matchingDepartment], total: 3 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useDeleteInboxDepartment: () => ({ mutateAsync: removeDept, isPending: Vue.ref(false) }),
    }, { companyPolicy: 'manual' })

    const reply: InboxCannedReply = { id: 9, shortcut: 'welcome', body: 'مرحبًا بك' }
    const removeReply = vi.fn().mockResolvedValue(undefined)
    const cannedMount = mountScript(cannedFile, {
      returnToQuery,
      saveErrorMessage,
      useRoute: () => ({ fullPath: '/inbox/canned-replies' }),
      useInboxCannedReplies: () => ({ data: Vue.ref({ items: [reply], total: 1 }), isLoading: Vue.ref(false), error: Vue.ref(null), refetch: vi.fn() }),
      useDeleteInboxCannedReply: () => ({ mutateAsync: removeReply, isPending: Vue.ref(false) }),
    }, {})

    try {
      expect(deptMount.state.hasCustomPolicy(department)).toBe(false)
      expect(deptMount.state.hasCustomPolicy(customDepartment)).toBe(true)
      expect(deptMount.state.hasCustomPolicy(matchingDepartment)).toBe(false)

      const deptActions = deptMount.state.rowActions(department)
      expect(deptActions[0]?.to).toEqual({
        path: '/settings/apps/inbox/departments/4/edit',
        query: { returnTo: '/settings/apps/inbox?tab=basics#departments' },
      })
      expect(deptActions[1]?.destructive).toBe(true)
      deptActions[1]?.onSelect?.()
      expect(deptMount.state.deleting).toEqual(department)
      await deptMount.state.confirmDelete()
      expect(deptMount.state.deleteError).toBe('in use')
      await deptMount.state.confirmDelete()
      expect(deptMount.state.deleting).toBeNull()
      expect(deptMount.state.deleteError).toBe('')

      const replyActions = cannedMount.state.rowActions(reply)
      expect(replyActions[0]?.to).toEqual({
        path: '/inbox/canned-replies/9/edit',
        query: { returnTo: '/inbox/canned-replies' },
      })
      expect(replyActions[1]?.destructive).toBe(true)
      replyActions[1]?.onSelect?.()
      await cannedMount.state.confirmDelete()
      expect(removeReply).toHaveBeenCalledWith(9)
      expect(cannedMount.state.deleting).toBeNull()
    } finally {
      deptMount.stop()
      cannedMount.stop()
    }
  })
})

describe('InboxDepartmentForm and InboxCannedReplyForm', () => {
  it('use SharedUnsavedChanges and SharedFormActions without toasts', () => {
    for (const file of [departmentFormFile, cannedFormFile]) {
      const source = readFileSync(file, 'utf8')
      expect(source).toContain('<SharedUnsavedChanges :dirty="dirty"')
      expect(source).toContain('<SharedFormActions>')
      expect(source).not.toContain('useToast')
    }
  })

  it('InboxDepartmentForm validates, tracks dirty state and clears dirty before emitting done', async () => {
    const save = vi.fn().mockResolvedValue({ id: 5, name: 'الدعم', members: [], assignment_policy: 'round_robin' })
    const { state, emitted, stop } = mountScript(departmentFormFile, {
      InboxDepartmentWriteSchema,
      saveErrorMessage,
      useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
      useSaveInboxDepartment: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    }, {})

    try {
      expect(state.dirty).toBe(false)
      expect(state.assignmentPolicy).toBeNull()
      await state.submit()
      expect(save).not.toHaveBeenCalled()
      expect(state.attempted).toBe(true)

      state.name = '  الدعم  '
      state.setMembers([7, 8])
      state.setAssignmentPolicy('round_robin')
      expect(state.dirty).toBe(true)

      await state.submit()
      expect(save).toHaveBeenCalledWith({ id: undefined, body: { name: 'الدعم', member_ids: [7, 8], assignment_policy: 'round_robin' } })
      expect(state.dirty).toBe(false)
      expect(emitted).toContainEqual(['done', undefined])

      state.setAssignmentPolicy('inherit')
      expect(state.assignmentPolicy).toBeNull()
    } finally {
      stop()
    }
  })

  it('InboxDepartmentForm leaves the members out of an edit while support may not change them', async () => {
    const existing: InboxDepartment = { id: 8, name: 'المواعيد', members: [{ id: 10, name: 'سارة' }], assignment_policy: null }
    const saved = async (locked: boolean, props: { department?: InboxDepartment }) => {
      const save = vi.fn().mockResolvedValue(existing)
      const { state, stop } = mountScript(departmentFormFile, {
        InboxDepartmentWriteSchema,
        saveErrorMessage,
          useApprovalSettingsLock: () => ({ locked: Vue.ref(locked), reason: Vue.ref(undefined) }),
        useSaveInboxDepartment: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
      }, props)
      state.name = 'الاستقبال'
      await state.submit()
      stop()
      return save.mock.calls
    }

    expect(await saved(true, { department: existing })).toEqual([[{ id: 8, body: { name: 'الاستقبال', assignment_policy: null } }]])
    expect(await saved(false, { department: existing })).toEqual([[{ id: 8, body: { name: 'الاستقبال', member_ids: [10], assignment_policy: null } }]])
    expect(await saved(true, {})).toEqual([[{ id: undefined, body: { name: 'الاستقبال', member_ids: [], assignment_policy: null } }]])
  })

  it('InboxDepartmentForm offers every assignment policy without asking about automation', () => {
    const { state, stop } = mountScript(departmentFormFile, {
      InboxDepartmentWriteSchema,
      saveErrorMessage,
      useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
      useSaveInboxDepartment: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
    }, {})

    try {
      expect(state.policyItems.map((item: { value: string; disabled?: boolean }) => [item.value, item.disabled ?? false])).toEqual([
        ['inherit', false],
        ['manual', false],
        ['round_robin', false],
        ['least_open', false],
      ])
    } finally {
      stop()
    }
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

  it('renders SharedForbiddenState when no parts are visible and overlays /new create panels while routing /edit as sub-pages', () => {
    const source = readFileSync(inboxSettingsPageFile, 'utf8')
    expect(source).toContain('<SharedForbiddenState v-if="!parts.length"')
    expect(source).toContain('to="/settings/apps/inbox/working-hours"')
    expect(source).toContain('<SharedSettingsNavList')
    expect(source).toContain('<SharedSettingsNavRow')
    expect(source).toContain(':variant="domainTabs.length ? \'pill\' : \'underline\'"')

    const route = Vue.reactive({ path: '/settings/apps/inbox' })
    const stub = {}
    const { state, stop } = mountScript(inboxSettingsPageFile, {
      InboxCampaignSettingsCard: stub,
      InboxAgentsSection: stub,
      InboxAutoMessagesSection: stub,
      InboxChannelsSection: stub,
      InboxDepartmentsSection: stub,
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
      for (const overlaid of ['/settings/apps/inbox', '/settings/apps/inbox/channels/new', '/settings/apps/inbox/departments/new']) {
        route.path = overlaid
        expect(state.isSubPage, overlaid).toBe(false)
      }
      for (const subPage of ['/settings/apps/inbox/channels/4', '/settings/apps/inbox/departments/4/edit', '/settings/apps/inbox/working-hours', '/settings/apps/inbox/auto-messages/1']) {
        route.path = subPage
        expect(state.isSubPage, subPage).toBe(true)
      }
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
      InboxAutoMessagesSection: stub,
      InboxChannelsSection: stub,
      InboxDepartmentsSection: stub,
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

  it('renders InboxDepartmentHours cleanly inside departments/[id]/edit.vue without a redundant top divider or duplicated title', () => {
    const hoursSource = readFileSync(departmentHoursFile, 'utf8')
    const editSource = readFileSync(departmentEditPageFile, 'utf8')
    expect(hoursSource).not.toContain('border-t border-default pt-3')
    expect(hoursSource).toContain('<SharedSettingRow')
    expect(editSource).toContain("t('inbox.automation.hours.title')")
    expect(editSource).not.toContain("t('inbox.automation.hours.ownHours')")
  })
})

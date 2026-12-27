import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared, renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import { useSettingsForm } from '../../../composables/settings/useSettingsForm'

// Each leave policy is one SharedSettingsCard: its draft and revision come from useSettingsForm, and the card's `save`
// (driven by the page's one save bar) runs that card's submit. A save after someone else's answers 409, keeps the draft
// and locks the card until the current policy is reloaded explicitly.
const filename = resolve(import.meta.dirname, '../LeaveSettingsForm.vue')
const descriptor = parse(readFileSync(filename, 'utf8'), { filename }).descriptor
const code = ts.transpileModule(
  compileScript(descriptor, { id: 'leave-settings' }).content.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return'),
  { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } },
).outputText

type Policy = 'manager_approval' | 'direct_employee' | 'manager_only'
type Mode = 'manager_then_hr' | 'hr_only'
type Settings = { cancellation_policy: Policy; approval_mode: Mode; revision: number }
const settings = (over: Partial<Settings> = {}) => ({
  cancellation_policy: 'manager_approval' as Policy,
  approval_mode: 'manager_then_hr' as Mode,
  revision: 0,
  ...over,
})

function load({
  save = vi.fn(async (body: Settings) => settings({ ...body, revision: body.revision + 1 })),
  initial = settings(),
  reloadSettings = vi.fn(),
  supportLocked = false,
} = {}) {
  const bindings = {
    _defineComponent: Vue.defineComponent, ref: Vue.ref, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key }), useHydrated: () => Vue.ref(true),
    useSaveHrLeaveSettings: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    useSettingsForm,
    useHrLeaveApprovalProcess: () => ({ data: Vue.ref(undefined) }),
    useApprovalSettingsLock: () => ({ locked: Vue.ref(supportLocked), reason: Vue.ref(undefined) }),
  }
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const props = Vue.reactive({ settings: initial, canEdit: true, reloadSettings })
  return { props, save, reloadSettings, form: component.setup(props, { expose: () => {}, emit: vi.fn() }) }
}

beforeEach(() => { vi.stubGlobal('useI18n', () => ({ t: (key: string) => key })) })

describe('leave policy draft', () => {
  it('is read only for a locked support account and saves nothing', async () => {
    const { form, save } = load({ supportLocked: true })
    expect(form.locked.value).toBe(true)
    form.draft.value.cancellation_policy = 'manager_only'
    await form.submit()
    expect(form.approvalLocked.value).toBe(true)
    form.approvalDraft.value.approval_mode = 'hr_only'
    await form.submitApproval()
    expect(save).not.toHaveBeenCalled()
  })

  it('offers all three policies as option cards with hints and saves the draft with the revision it read', async () => {
    const { form, save } = load()
    expect(form.locked.value).toBe(false)
    expect(form.approvalLocked.value).toBe(false)
    expect(form.options.value).toEqual([
      { value: 'manager_approval', label: 'hr.leaveSettings.managerApproval', description: 'hr.leaveSettings.managerApprovalHint' },
      { value: 'direct_employee', label: 'hr.leaveSettings.directEmployee', description: 'hr.leaveSettings.directEmployeeHint' },
      { value: 'manager_only', label: 'hr.leaveSettings.managerOnly', description: 'hr.leaveSettings.managerOnlyHint' },
    ])
    form.draft.value.cancellation_policy = 'manager_only'
    expect(form.state.value.dirty).toBe(true)
    await form.submit()
    expect(save).toHaveBeenCalledWith({ cancellation_policy: 'manager_only', approval_mode: 'manager_then_hr', revision: 0 })
    expect(form.state.value.dirty).toBe(false)
  })

  it('shows the current approval mode and saves a change with the cancellation policy it leaves untouched', async () => {
    const { form, save } = load({ initial: settings({ cancellation_policy: 'manager_only', approval_mode: 'hr_only', revision: 2 }) })
    expect(form.approvalDraft.value).toEqual({ approval_mode: 'hr_only' })
    expect(form.approvalOptions.value).toEqual([
      { value: 'manager_then_hr', label: 'hr.leaveSettings.managerThenHr', description: 'hr.leaveSettings.managerThenHrHint' },
      { value: 'hr_only', label: 'hr.leaveSettings.hrOnly', description: 'hr.leaveSettings.hrOnlyHint' },
    ])
    form.approvalDraft.value.approval_mode = 'manager_then_hr'
    expect(form.approvalState.value.dirty).toBe(true)
    expect(form.state.value.dirty).toBe(false)
    await form.submitApproval()
    expect(save).toHaveBeenCalledWith({ cancellation_policy: 'manager_only', approval_mode: 'manager_then_hr', revision: 2 })
    expect(form.approvalState.value.dirty).toBe(false)
  })

  async function render(approval?: { process: object | null; href: string | null }) {
    const hydrated = Vue.ref(true)
    const OptionCards = loadShared(resolve(import.meta.dirname, '../../../../../../packages/ui/app/components/shared/form/OptionCards.vue'), {
      globals: { useHydrated: () => hydrated, useId: () => 'leave-policy-group' },
    })
    const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
    const alert = Vue.defineComponent({
      props: ['description', 'actions'],
      setup(props) { return () => Vue.h('div', [props.description, ...(props.actions ?? []).map((action: { label: string; to: string }) => Vue.h('a', { href: action.to }, action.label))]) },
    })
    return renderShared(
      filename,
      { settings: settings(), canEdit: true, reloadSettings: async () => settings() },
      {},
      {
        modules: { '@/composables/settings/useSettingsForm': { useSettingsForm }, '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }) } },
        globals: {
          useHydrated: () => hydrated,
          useSaveHrLeaveSettings: () => ({ mutateAsync: vi.fn(), isPending: Vue.ref(false) }),
          useHrLeaveApprovalProcess: () => ({ data: Vue.ref(approval) }),
        },
        stubs: {
          ...DEFAULT_STUBS,
          UAlert: alert,
          SharedSettingsCard: passthrough,
          SharedSettingRow: passthrough,
          SharedOptionCards: OptionCards,
        },
      },
    )
  }

  it('renders the policies as a radio group inside SharedOptionCards instead of a select with bare paragraphs', async () => {
    const html = await render()
    expect(html).toContain('role="radiogroup"')
    expect(html).toContain('type="radio"')
    expect(html).toContain('hr.leaveSettings.managerApprovalHint')
    expect(html).toContain('hr.leaveSettings.directEmployeeHint')
    expect(html).toContain('hr.leaveSettings.managerOnlyHint')
    expect(html).toContain('hr.leaveSettings.managerThenHrHint')
    expect(html).toContain('hr.leaveSettings.hrOnlyHint')
    expect(html).not.toContain('<select')
  })

  it('says a published process decides instead of the approval mode, with a link to its editor', async () => {
    const html = await render({ process: { id: 1 }, href: '/settings/apps/hr/leave-approval/edit' })
    expect(html).toContain('hr.leaveSettings.publishedProcess')
    expect(html).toContain('href="/settings/apps/hr/leave-approval/edit"')
    expect(html).not.toContain('hr.leaveSettings.approvalHint')
    expect(html).toContain('type="radio"')
  })

  it('says nothing about a process when none is published or the answer is refused', async () => {
    for (const approval of [undefined, { process: null, href: null }]) {
      expect(await render(approval)).not.toContain('hr.leaveSettings.publishedProcess')
    }
  })

  it('keeps the draft, locks on a 409 and saves again only after an explicit reload', async () => {
    const save = vi.fn().mockRejectedValue(new ApiError(409, 'conflict', 'changed'))
    const reloadSettings = vi.fn(async () => settings({ cancellation_policy: 'manager_only', revision: 4 }))
    const { form } = load({ save, initial: settings({ revision: 3 }), reloadSettings })
    form.draft.value.cancellation_policy = 'direct_employee'
    await form.submit()
    expect(form.state.value.conflict).toBe(true)
    expect(form.state.value.message).toBe('app.settingsConflict')
    expect(form.draft.value.cancellation_policy).toBe('direct_employee')
    // The card is locked: a second press writes nothing.
    await form.submit()
    expect(save).toHaveBeenCalledTimes(1)
    await form.reload()
    expect(reloadSettings).toHaveBeenCalledTimes(1)
    expect(form.state.value.conflict).toBe(false)
    expect(form.draft.value.cancellation_policy).toBe('manager_only')
  })

  it('keeps the draft across a background refetch and saves with the newest revision the page knows', async () => {
    const { form, props, save } = load({ initial: settings({ revision: 2 }) })
    form.draft.value.cancellation_policy = 'direct_employee'
    // The page refetched and the policy this card owns is unchanged, so the draft stays editable.
    props.settings = settings({ revision: 5 })
    await Vue.nextTick()
    expect(form.state.value.conflict).toBe(false)
    expect(form.draft.value.cancellation_policy).toBe('direct_employee')
    await form.submit()
    expect(save).toHaveBeenCalledWith({ cancellation_policy: 'direct_employee', approval_mode: 'manager_then_hr', revision: 5 })
  })

  it('locks a dirty card when a refetch changed the policy it owns, instead of overwriting the draft', async () => {
    const { form, props } = load({ initial: settings({ revision: 2 }) })
    form.draft.value.cancellation_policy = 'direct_employee'
    props.settings = settings({ cancellation_policy: 'manager_only', revision: 3 })
    await Vue.nextTick()
    expect(form.state.value.conflict).toBe(true)
    expect(form.draft.value.cancellation_policy).toBe('direct_employee')
  })

  it('a failed reload keeps the draft and the conflict, and another reload recovers', async () => {
    const save = vi.fn().mockRejectedValue(new ApiError(409, 'conflict', 'changed'))
    const reloadSettings = vi.fn()
      .mockRejectedValueOnce(new Error('offline'))
      .mockResolvedValue(settings({ cancellation_policy: 'manager_only', revision: 4 }))
    const { form } = load({ save, initial: settings({ revision: 3 }), reloadSettings })
    form.draft.value.cancellation_policy = 'direct_employee'
    await form.submit()
    await form.reload()
    expect(form.state.value.reloadFailed).toBe(true)
    expect(form.state.value.conflict).toBe(true)
    expect(form.draft.value.cancellation_policy).toBe('direct_employee')
    await form.reload()
    expect(form.state.value.reloadFailed).toBe(false)
    expect(form.state.value.conflict).toBe(false)
    expect(form.draft.value.cancellation_policy).toBe('manager_only')
  })
})

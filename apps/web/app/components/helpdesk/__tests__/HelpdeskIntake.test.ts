import { readFileSync } from 'node:fs'
import type { Intake, RequestType } from '@liwan/contracts'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../../composables/useApi'
import { saveErrorMessage } from '../../../utils/formFeedback'
import { HELPDESK_INTAKE_PRIORITY } from '../helpdeskStatus'

const intakeFormFile = new URL('../settings/HelpdeskIntakeForm.vue', import.meta.url).pathname
const requestTypeFormFile = new URL('../settings/HelpdeskRequestTypeForm.vue', import.meta.url).pathname
const intakesFile = new URL('../settings/HelpdeskIntakesSection.vue', import.meta.url).pathname
const requestTypesFile = new URL('../settings/HelpdeskRequestTypesSection.vue', import.meta.url).pathname
const settingsPageFile = new URL('../../../pages/settings/apps/helpdesk/index.vue', import.meta.url).pathname

function mountSfc(file: string, bindings: Record<string, unknown>, props: Record<string, unknown>) {
  const script = compileScript(parse(readFileSync(file, 'utf8'), { filename: file }).descriptor, { id: file }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const emitted: Array<[string, unknown]> = []
  const reactiveProps = Vue.reactive(props) as Record<string, unknown>
  const vue = Object.fromEntries(Object.entries(Vue).filter(([name]) => /^[A-Za-z_$][\w$]*$/.test(name) && name !== 'default'))
  const all = {
    ...vue,
    _defineComponent: Vue.defineComponent,
    _unref: Vue.unref,
    useI18n: () => ({ t: (key: string) => key }),
    useHydrated: () => Vue.ref(true),
    useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(undefined) }),
    useRoute: () => ({ fullPath: '/settings/apps/helpdesk' }),
    saveErrorMessage,
    HELPDESK_INTAKE_PRIORITY,
    ...bindings,
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(all), code)(...Object.values(all))
  const scope = Vue.effectScope()
  const state = Vue.proxyRefs(scope.run(() => component.setup(reactiveProps, { expose: () => {}, emit: (name: string, value?: unknown) => emitted.push([name, value]) })))
  return { state, emitted, stop: () => scope.stop() }
}

const teams = [{ id: 1, name: 'الدعم التقني' }, { id: 2, name: 'الصيانة' }]
const categories = [{ id: 31, complete_name: 'الفوترة' }]
const intake: Intake = { id: 91, name: 'تطبيق الفوترة', enabled: true, team: teams[0]!, category: { id: 31, name: 'الفوترة' }, priority: '2' }
const requestType: RequestType = { code: 'issue', team: teams[1]!, next_step_ar: 'استلمنا بلاغك', next_step_en: 'We got your report' }

describe('HelpdeskIntakeForm', () => {
  const mountForm = (props: Record<string, unknown> = {}, supportLocked = false) => {
    const create = vi.fn().mockResolvedValue(intake)
    const update = vi.fn().mockResolvedValue(intake)
    const mount = mountSfc(intakeFormFile, {
      useApprovalSettingsLock: () => ({ locked: Vue.ref(supportLocked), reason: Vue.ref(undefined) }),
      useCreateHelpdeskIntake: () => ({ mutateAsync: create, isPending: Vue.ref(false) }),
      useUpdateHelpdeskIntake: () => ({ mutateAsync: update, isPending: Vue.ref(false) }),
    }, { teams, categories, ...props })
    return { mount, create, update }
  }

  it('asks for a name before creating, then sends no choice as null so the settings decide', async () => {
    const { mount, create } = mountForm()
    try {
      await mount.state.submit()
      expect(mount.state.attempted).toBe(true)
      expect(mount.state.nameError).toBe('helpdesk.settings.resources.nameRequired')
      expect(create).not.toHaveBeenCalled()
      mount.state.name = '  تطبيق جديد '
      await mount.state.submit()
      expect(create).toHaveBeenCalledWith({ name: 'تطبيق جديد', enabled: true, team_id: null, category_id: null, priority: null })
      expect(mount.emitted).toContainEqual(['done', undefined])
    } finally {
      mount.stop()
    }
  })

  it('leaves the team out of an edit support may not change, and still lets it name the first one', async () => {
    const held = mountForm({ intake }, true)
    held.mount.state.name = 'اسم آخر'
    await held.mount.state.submit()
    expect(held.update.mock.calls[0]?.[0].body).toEqual({ name: 'اسم آخر', enabled: true, category_id: 31, priority: '2' })
    held.mount.stop()
    const free = mountForm({ intake: { ...intake, team: null } }, true)
    free.mount.state.teamId = '2'
    await free.mount.state.submit()
    expect(free.update.mock.calls[0]?.[0].body).toMatchObject({ team_id: 2 })
    free.mount.stop()
  })

  it('edits the chosen intake with its team, category and priority, and switches it off', async () => {
    const { mount, update, create } = mountForm({ intake })
    try {
      expect(mount.state.dirty).toBe(false)
      mount.state.enabled = false
      mount.state.teamId = '2'
      mount.state.priority = '3'
      expect(mount.state.dirty).toBe(true)
      await mount.state.submit()
      expect(create).not.toHaveBeenCalled()
      expect(update).toHaveBeenCalledWith({
        id: 91, body: { name: 'تطبيق الفوترة', enabled: false, team_id: 2, category_id: 31, priority: '3' },
      })
    } finally {
      mount.stop()
    }
  })

  it('keeps the form open and shows the server message when the save is refused', async () => {
    const { mount, create } = mountForm()
    create.mockRejectedValue(new ApiError(422, 'invalid', 'Team belongs to another company'))
    try {
      mount.state.name = 'تطبيق'
      await mount.state.submit()
      expect(mount.emitted.some(([name]) => name === 'done')).toBe(false)
      expect(saveErrorMessage(mount.state.failure, 'fallback', 'uncertain')).toBe('Team belongs to another company')
    } finally {
      mount.stop()
    }
  })

  it('offers the four priorities and the settings default', () => {
    const { mount } = mountForm()
    try {
      expect(mount.state.priorityItems.map((item: { value: string }) => item.value)).toEqual(['none', '0', '1', '2', '3'])
      expect(mount.state.priorityItems[4].label).toBe('helpdesk.priority.urgent')
    } finally {
      mount.stop()
    }
  })
})

describe('HelpdeskRequestTypeForm', () => {
  const mountForm = () => {
    const mutateAsync = vi.fn().mockResolvedValue(requestType)
    const mount = mountSfc(requestTypeFormFile, {
      useUpdateHelpdeskRequestType: () => ({ mutateAsync, isPending: Vue.ref(false) }),
    }, { requestType, teams })
    return { mount, mutateAsync }
  }

  it('sends only the team when only the team changed, so no default text becomes an override', async () => {
    const { mount, mutateAsync } = mountForm()
    try {
      mount.state.teamId = 'none'
      await mount.state.submit()
      expect(mutateAsync).toHaveBeenCalledWith({ code: 'issue', body: { team_id: null } })
      expect(mount.emitted).toContainEqual(['done', undefined])
    } finally {
      mount.stop()
    }
  })

  it('sends a changed text trimmed, and only that text', async () => {
    const { mount, mutateAsync } = mountForm()
    try {
      mount.state.nextStepAr = '  شكرًا لك  '
      await mount.state.submit()
      expect(mutateAsync).toHaveBeenCalledWith({ code: 'issue', body: { next_step_ar: 'شكرًا لك' } })
    } finally {
      mount.stop()
    }
  })

  it('sends nothing and closes when nothing changed', async () => {
    const { mount, mutateAsync } = mountForm()
    try {
      mount.state.nextStepEn = `${requestType.next_step_en}  `
      await mount.state.submit()
      expect(mutateAsync).not.toHaveBeenCalled()
      expect(mount.emitted).toContainEqual(['done', undefined])
    } finally {
      mount.stop()
    }
  })

  it('refuses an empty next step in either language', async () => {
    const { mount, mutateAsync } = mountForm()
    try {
      mount.state.nextStepEn = '   '
      await mount.state.submit()
      expect(mutateAsync).not.toHaveBeenCalled()
      expect(mount.state.nextStepError('')).toBe('helpdesk.settings.requestTypes.nextStepRequired')
      expect(mount.state.nextStepError('ok')).toBeUndefined()
    } finally {
      mount.stop()
    }
  })
})

describe('HelpdeskIntakesSection', () => {
  const mountSection = (props: Record<string, unknown> = {}) => {
    const mutateAsync = vi.fn().mockResolvedValue(intake)
    const mount = mountSfc(intakesFile, {
      useUpdateHelpdeskIntake: () => ({ mutateAsync, isPending: Vue.ref(false) }),
    }, { rows: [intake], canEdit: true, ...props })
    return { mount, mutateAsync }
  }

  it('switches an intake off with a partial patch, never a delete', async () => {
    const { mount, mutateAsync } = mountSection()
    try {
      await mount.state.toggle(intake, false)
      expect(mutateAsync).toHaveBeenCalledWith({ id: 91, body: { enabled: false } })
    } finally {
      mount.stop()
    }
  })

  it('does nothing for a read-only viewer and reports a refused switch', async () => {
    const readOnly = mountSection({ canEdit: false })
    const failing = mountSection()
    failing.mutateAsync.mockRejectedValue(new ApiError(404, 'not_found', 'Intake does not exist'))
    try {
      await readOnly.mount.state.toggle(intake, false)
      expect(readOnly.mutateAsync).not.toHaveBeenCalled()
      await failing.mount.state.toggle(intake, false)
      expect(failing.mount.state.failure).toBe('Intake does not exist')
    } finally {
      readOnly.mount.stop()
      failing.mount.stop()
    }
  })

  it('describes where an intake sends its tickets and names the settings when it sets nothing', () => {
    const { mount } = mountSection()
    try {
      expect(mount.state.summary(intake)).toBe('helpdesk.settings.intakes.team: الدعم التقني · helpdesk.settings.intakes.category: الفوترة · helpdesk.columns.priority: helpdesk.priority.high')
      expect(mount.state.summary({ ...intake, team: null, category: null, priority: null })).toBe('helpdesk.settings.intakes.team: helpdesk.settings.intakes.fromSettings')
    } finally {
      mount.stop()
    }
  })
})

describe('Helpdesk product intake structure', () => {
  it('creates and edits intakes and request types on routes, and never offers a delete or a new request type', () => {
    const intakes = readFileSync(intakesFile, 'utf8')
    expect(intakes).toContain('/settings/apps/helpdesk/intakes/new')
    expect(intakes).toContain('/settings/apps/helpdesk/intakes/${row.id}/edit')
    expect(intakes).not.toContain('DELETE')
    expect(intakes).not.toContain('icon="i-lucide-trash')
    const types = readFileSync(requestTypesFile, 'utf8')
    expect(types).toContain('/settings/apps/helpdesk/request-types/${row.code}/edit')
    expect(types).not.toContain('/new')
  })

  it('shows both sections on the settings page behind its settings capability', () => {
    const page = readFileSync(settingsPageFile, 'utf8')
    expect(page).toContain('useHelpdeskIntakes(canRead)')
    expect(page).toContain('useHelpdeskRequestTypes(canRead)')
    expect(page).toContain('<HelpdeskIntakesSection')
    expect(page).toContain('<HelpdeskRequestTypesSection')
  })
})

import { defineComponent, getCurrentInstance, h, nextTick, onMounted, ref } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { SettingsSaveEntry, SettingsSaveRegistry } from '../../../../composables/useSettingsSave'
import { DEFAULT_STUBS, loadShared, renderShared } from '../../../../../test/helpers/renderShared'
import { createHostNode, hostRenderer } from '../../../../../test/helpers/hostRenderer'
import * as settingsSave from '../../../../composables/useSettingsSave'

// The section stub draws its actions slot too, where the view-only and unsaved badges sit.
const SharedRecordSection = defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => h('section', attrs, [slots.actions?.(), slots.default?.()]),
})
const stubs = { SharedRecordSection }

/** A stand-in page registry: it records what the card registers, as the real one does. */
function pageRegistry() {
  const entries = new Map<string, SettingsSaveEntry>()
  const registry: SettingsSaveRegistry = {
    total: { value: 0 } as never,
    pending: { value: 0 } as never,
    defaultsPending: { value: 0 } as never,
    saving: { value: false } as never,
    failed: { value: false } as never,
    register(entry) {
      entries.set(entry.id, entry)
      return () => { entries.delete(entry.id) }
    },
    saveAll: async () => undefined,
    revertAll: () => undefined,
  }
  return { registry, entries }
}

const render = (props: Record<string, unknown>, registry?: SettingsSaveRegistry) =>
  renderShared('SettingsCard', { id: 'followup', title: 'Follow-up', canEdit: true, ...props }, {
    default: () => h('p', 'FIELDS'),
  }, {
    stubs,
    modules: { '../../../composables/useSettingsSave': { useSettingsSaveRegistry: () => registry ?? null } },
  })

describe('SharedSettingsCard', () => {
  it('is the anchored panel card with its fields as setting rows and one footer: revert, then save', async () => {
    const html = await render({ dirty: true })
    expect(html).toContain('id="followup"')
    expect(html).toContain('liwan-settings-anchor')
    expect(html).toContain('variant="panel"')
    expect(html).toMatch(/class="liwan-setting-rows">(<!--\[-->)?<p>FIELDS<\/p>/)
    expect(html.indexOf('app.revert')).toBeLessThan(html.indexOf('app.saveChanges'))
    expect(html).not.toContain('app.viewOnly')
    expect(html).not.toContain('app.unsaved')
  })

  it('shows a viewer the view-only badge and no footer', async () => {
    const html = await render({ canEdit: false })
    expect(html).toContain('app.viewOnly')
    expect(html).not.toContain('app.saveChanges')
    expect(html).not.toContain('app.revert')
  })

  it('shows a failed save inside the card, and on a conflict the reload button', async () => {
    const html = await render({ dirty: true, conflict: true, message: 'CHANGED' })
    expect(html).toContain('app.saveFailed')
    expect(html).toContain('CHANGED')
    expect(html).toContain('app.reloadCurrent')
  })

  it('registers with the settings page and draws no footer, only the unsaved badge while dirty', async () => {
    const page = pageRegistry()
    const dirty = await render({ dirty: true }, page.registry)
    expect([...page.entries.keys()]).toEqual(['followup'])
    expect(page.entries.get('followup')?.dirty).toBe(true)
    expect(dirty).toContain('app.unsaved')
    expect(dirty).not.toContain('app.cardSaved')
    expect(dirty).not.toContain('app.revert')
    expect(dirty).not.toContain('app.saveChanges')

    const clean = await render({}, pageRegistry().registry)
    expect(clean).not.toContain('app.unsaved')
    expect(clean).toContain('app.cardSaved')
  })

  it('never labels unmanaged, view-only, saving or failed cards as saved', async () => {
    expect(await render({})).not.toContain('app.cardSaved')
    for (const props of [{ canEdit: false }, { saving: true }, { conflict: true }, { message: 'failed' }, { saveLabel: 'Apply' }, { defaultPending: true }]) {
      expect(await render(props, pageRegistry().registry)).not.toContain('app.cardSaved')
    }
  })

  it('shows the default-setting badge instead of saved when defaultPending is true and clean, and reports defaultPending to the page registry', async () => {
    const editablePage = pageRegistry()
    const cleanDefault = await render({ defaultPending: true }, editablePage.registry)
    expect(cleanDefault).toContain('data-testid="settings-card-default"')
    expect(cleanDefault).toContain('app.defaultUnsaved')
    expect(cleanDefault).not.toContain('data-testid="settings-card-saved"')
    expect(cleanDefault).not.toContain('app.cardSaved')
    expect(editablePage.entries.get('followup')?.defaultPending).toBe(true)

    const readonlyPage = pageRegistry()
    expect(await render({ defaultPending: true, canEdit: false }, readonlyPage.registry)).not.toContain('data-testid="settings-card-default"')
    expect(readonlyPage.entries.get('followup')?.defaultPending).toBe(false)

    const cleanPage = pageRegistry()
    await render({ defaultPending: false }, cleanPage.registry)
    expect(cleanPage.entries.get('followup')?.defaultPending).toBe(false)

    for (const props of [
      { defaultPending: true, dirty: true },
      { defaultPending: true, saving: true },
      { defaultPending: true, conflict: true },
      { defaultPending: true, message: 'failed' },
      { defaultPending: true, canEdit: false },
    ]) {
      expect(await render(props, pageRegistry().registry)).not.toContain('data-testid="settings-card-default"')
    }
  })

  it('syncs defaultPending changes to the page registry reactively', async () => {
    const page = pageRegistry()
    const quiet = defineComponent(() => () => h('i'))
    const UForm = defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => h('form', attrs, slots.default?.()) })
    const Card = loadShared('SettingsCard', { modules: { '../../../composables/useSettingsSave': { ...settingsSave, useSettingsSaveRegistry: () => page.registry } } })
    const defaultPending = ref(true)
    const Host = defineComponent({
      setup: () => () => h(Card, { id: 'c', title: 'C', canEdit: true, defaultPending: defaultPending.value }),
    })
    const app = hostRenderer.createApp(Host)
    for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, UForm, SharedUnsavedChanges: quiet, SharedRecordSection, SharedFormActions: quiet })) app.component(name, stub)
    app.mount(createHostNode())

    expect(page.entries.get('c')?.defaultPending).toBe(true)
    defaultPending.value = false
    await nextTick()
    expect(page.entries.get('c')?.defaultPending).toBe(false)
  })

  it('runs its save handler and resolves after it when the page bar asks, and reverts through its event', async () => {
    const page = pageRegistry()
    let saved = false
    await render({ dirty: true, onSave: async () => { saved = true } }, page.registry)
    const entry = page.entries.get('followup')!
    await entry.submit()
    expect(saved).toBe(true)
    expect(entry.revert).toBeTypeOf('function')
  })

  it('tells the page whether the viewer may edit it, so a view-only card never counts toward the bar', async () => {
    const page = pageRegistry()
    await render({ canEdit: false }, page.registry)
    expect(page.entries.get('followup')?.editable).toBe(false)
  })

  it('keeps its own footer for an action card with a save label, even inside a settings page', async () => {
    const page = pageRegistry()
    const html = await render({ dirty: true, saveLabel: 'APPLY PRESET' }, page.registry)
    expect(html).toContain('APPLY PRESET')
    expect(html).toContain('app.revert')
    expect(html.indexOf('app.revert')).toBeLessThan(html.indexOf('APPLY PRESET'))
    expect(html).not.toContain('app.unsaved')
    expect(page.entries.size).toBe(0)
  })
})

describe('SharedSettingsCard focus after a failed save', () => {
  type Control = { focus: ReturnType<typeof vi.fn>, scrollIntoView: ReturnType<typeof vi.fn> }
  const makeControl = (): Control => ({ focus: vi.fn(), scrollIntoView: vi.fn() })

  /** Mounts the card against the host tree; the UForm stub answers `querySelector` with a fake invalid control. */
  function mountCard(failure: string, control: Control | null): SettingsSaveEntry {
    const UForm = defineComponent({
      inheritAttrs: false,
      setup(_, { attrs, slots }) {
        const instance = getCurrentInstance()!
        onMounted(() => { (instance.proxy!.$el as { querySelector: unknown }).querySelector = () => control })
        return () => h('form', attrs, slots.default?.())
      },
    })
    const quiet = defineComponent(() => () => h('i'))
    const page = pageRegistry()
    const Card = loadShared('SettingsCard', { modules: { '../../../composables/useSettingsSave': { ...settingsSave, useSettingsSaveRegistry: () => page.registry } } })
    const message = ref('')
    const Host = defineComponent({
      setup: () => () => h(Card, { id: 'c', title: 'C', canEdit: true, dirty: true, message: message.value, onSave: async () => { message.value = failure } }),
    })
    const app = hostRenderer.createApp(Host)
    for (const [name, stub] of Object.entries({ ...DEFAULT_STUBS, UForm, SharedUnsavedChanges: quiet, SharedRecordSection, SharedFormActions: quiet })) app.component(name, stub)
    app.mount(createHostNode())
    return page.entries.get('c')!
  }

  it('saves without moving focus, so the page bar can focus the first failing card alone', async () => {
    const control = makeControl()
    await mountCard('NO', control).submit()
    expect(control.focus).not.toHaveBeenCalled()
  })

  it('focuses the first invalid control and centres it when asked after a failed save', async () => {
    const control = makeControl()
    const entry = mountCard('NO', control)
    await entry.submit()
    expect(entry.focusFailure()).toBe(true)
    expect(control.focus).toHaveBeenCalledWith({ preventScroll: true })
    expect(control.scrollIntoView).toHaveBeenCalledWith({ block: 'center' })
  })

  it('has nothing to focus when no control is invalid and the failure alert is not drawn', async () => {
    const entry = mountCard('', null)
    await entry.submit()
    expect(entry.focusFailure()).toBe(false)
  })
})

describe('SharedSettingsList', () => {
  const list = (props: Record<string, unknown>) => renderShared('SettingsList', { id: 'sources', title: 'Sources', canEdit: true, ...props }, {
    default: () => h('li', 'ROW'),
    add: () => h('input', { 'aria-label': 'NEW' }),
  }, { stubs })

  it('is the anchored panel card with the rows and an add form', async () => {
    const html = await list({})
    expect(html).toContain('id="sources"')
    expect(html).toContain('<li>ROW</li>')
    expect(html).toContain('aria-label="NEW"')
    expect(html).toContain('app.list.add')
  })

  it('hides the add form from a viewer and says the list is empty', async () => {
    const html = await list({ canEdit: false, empty: true })
    expect(html).toContain('app.viewOnly')
    expect(html).toContain('app.list.empty')
    expect(html).not.toContain('app.list.add')
  })
})

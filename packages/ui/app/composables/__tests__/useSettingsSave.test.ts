import { describe, expect, it, vi } from 'vitest'
import { defineComponent, h, reactive } from 'vue'
import { createHostNode, hostRenderer } from '../../../test/helpers/hostRenderer'
import { focusFirstInvalidControl, provideSettingsSave, type SettingsSaveEntry, type SettingsSaveOptions, type SettingsSaveRegistry } from '../useSettingsSave'

const entry = (id: string, patch: Partial<SettingsSaveEntry> = {}): SettingsSaveEntry => reactive({
  id, editable: true, dirty: false, saving: false, conflict: false, failed: false, submit: vi.fn(async () => undefined), focusFailure: vi.fn(() => true), revert: vi.fn(), ...patch,
})

/** `provide` needs a component instance, so the registry is provided from a throwaway root. */
function withRegistry(options?: SettingsSaveOptions): SettingsSaveRegistry {
  let registry: SettingsSaveRegistry | undefined
  const Root = defineComponent({
    setup() { registry = provideSettingsSave(options); return () => h('i') },
  })
  const app = hostRenderer.createApp(Root)
  app.mount(createHostNode())
  if (!registry) throw new Error('the root did not provide a settings save registry')
  return registry
}

describe('useSettingsSaveRegistry', () => {
  it('is a no-op when nothing is registered', () => {
    const registry = withRegistry()
    expect(registry.total.value).toBe(0)
    expect(registry.pending.value).toBe(0)
    expect(registry.defaultsPending.value).toBe(0)
    expect(registry.saving.value).toBe(false)
    expect(registry.failed.value).toBe(false)
    expect(() => { registry.saveAll(); registry.revertAll() }).not.toThrow()
  })

  it('counts the dirty cards, reports saving and failure, and forgets an unregistered card', () => {
    const registry = withRegistry()
    const clean = entry('clean')
    const dirty = entry('dirty', { dirty: true })
    const failing = entry('failing', { dirty: true, failed: true, saving: true })
    const unregisterClean = registry.register(clean)
    registry.register(dirty)
    registry.register(failing)

    expect(registry.total.value).toBe(3)
    expect(registry.pending.value).toBe(2)
    expect(registry.saving.value).toBe(true)
    expect(registry.failed.value).toBe(true)

    unregisterClean()
    expect(registry.total.value).toBe(2)
    dirty.dirty = false
    failing.dirty = false
    failing.failed = false
    failing.saving = false
    expect(registry.pending.value).toBe(0)
    expect(registry.saving.value).toBe(false)
    expect(registry.failed.value).toBe(false)
  })

  it('counts clean defaultPending cards and excludes dirty, saving, conflicted or failed ones', () => {
    const registry = withRegistry()
    const clean = entry('clean')
    const defaultOnly = entry('defaultOnly', { defaultPending: true })
    const dirtyDefault = entry('dirtyDefault', { dirty: true, defaultPending: true })
    const savingDefault = entry('savingDefault', { saving: true, defaultPending: true })
    const conflictDefault = entry('conflictDefault', { conflict: true, defaultPending: true })
    const failedDefault = entry('failedDefault', { failed: true, defaultPending: true })
    for (const candidate of [clean, defaultOnly, dirtyDefault, savingDefault, conflictDefault, failedDefault]) registry.register(candidate)

    expect(registry.defaultsPending.value).toBe(1)

    defaultOnly.defaultPending = false
    expect(registry.defaultsPending.value).toBe(0)

    dirtyDefault.dirty = false
    expect(registry.defaultsPending.value).toBe(1)
  })

  it('saveAll submits dirty and defaultPending cards, leaving out clean, conflicted or already saving ones', async () => {
    const registry = withRegistry()
    const clean = entry('clean')
    const dirty = entry('dirty', { dirty: true })
    const defaultOnly = entry('defaultOnly', { defaultPending: true })
    const conflicted = entry('conflicted', { dirty: true, conflict: true })
    const conflictedDefault = entry('conflictedDefault', { defaultPending: true, conflict: true })
    const saving = entry('saving', { dirty: true, saving: true })
    const savingDefault = entry('savingDefault', { defaultPending: true, saving: true })
    for (const candidate of [clean, dirty, defaultOnly, conflicted, conflictedDefault, saving, savingDefault]) registry.register(candidate)

    await registry.saveAll()

    expect(dirty.submit).toHaveBeenCalledTimes(1)
    expect(defaultOnly.submit).toHaveBeenCalledTimes(1)
    expect(clean.submit).not.toHaveBeenCalled()
    expect(conflicted.submit).not.toHaveBeenCalled()
    expect(conflictedDefault.submit).not.toHaveBeenCalled()
    expect(saving.submit).not.toHaveBeenCalled()
    expect(savingDefault.submit).not.toHaveBeenCalled()
  })

  it('saveAll saves the cards one after another, so each reads the revision the previous save stored', async () => {
    const registry = withRegistry()
    let finishFirst: () => void = () => undefined
    const first = entry('first', { dirty: true, submit: vi.fn(() => new Promise<void>((done) => { finishFirst = done })) })
    const second = entry('second', { dirty: true, submit: vi.fn(async () => undefined) })
    registry.register(first)
    registry.register(second)

    const all = registry.saveAll()
    expect(first.submit).toHaveBeenCalledTimes(1)
    expect(second.submit).not.toHaveBeenCalled()
    expect(registry.saving.value).toBe(true)

    finishFirst()
    await all
    expect(second.submit).toHaveBeenCalledTimes(1)
    expect(registry.saving.value).toBe(false)
  })

  it('counts only the cards the viewer may edit, so a view-only page has nothing to save', () => {
    const registry = withRegistry()
    registry.register(entry('viewer', { editable: false, dirty: true }))
    expect(registry.total.value).toBe(0)
    expect(registry.pending.value).toBe(0)
    registry.register(entry('editor'))
    expect(registry.total.value).toBe(1)
  })

  it('revertAll reverts a card that failed after its value was typed back, and a failed default confirmation', () => {
    const registry = withRegistry()
    const typedBack = entry('typedBack', { dirty: false, failed: true })
    const failedDefault = entry('failedDefault', { dirty: false, defaultPending: true, failed: true })
    for (const candidate of [typedBack, failedDefault]) registry.register(candidate)

    registry.revertAll()

    expect(typedBack.revert).toHaveBeenCalledTimes(1)
    expect(failedDefault.revert).toHaveBeenCalledTimes(1)
  })

  it('revertAll reverts every dirty card and nothing else', () => {
    const registry = withRegistry()
    const clean = entry('clean')
    const defaultOnly = entry('defaultOnly', { defaultPending: true })
    const first = entry('first', { dirty: true })
    const second = entry('second', { dirty: true, conflict: true })
    for (const candidate of [clean, defaultOnly, first, second]) registry.register(candidate)

    registry.revertAll()

    expect(first.revert).toHaveBeenCalledTimes(1)
    expect(second.revert).toHaveBeenCalledTimes(1)
    expect(clean.revert).not.toHaveBeenCalled()
    expect(defaultOnly.revert).not.toHaveBeenCalled()
  })

  it('keeps one entry per card id and unregisters only the registration that is current', () => {
    const registry = withRegistry()
    const first = entry('profile', { dirty: true })
    const second = entry('profile', { dirty: true })
    const unregisterFirst = registry.register(first)
    const unregisterSecond = registry.register(second)

    expect(registry.pending.value).toBe(1)
    unregisterFirst()
    expect(registry.pending.value).toBe(1)
    unregisterSecond()
    expect(registry.pending.value).toBe(0)
  })
})

describe('focusFirstInvalidControl', () => {
  it('focuses the first invalid control without scrolling to it, then centres it instantly', () => {
    const control = { focus: vi.fn(), scrollIntoView: vi.fn() }
    const root = { querySelector: vi.fn(() => control) }
    expect(focusFirstInvalidControl(root as never)).toBe(true)
    expect(root.querySelector).toHaveBeenCalledWith('[aria-invalid="true"]')
    expect(control.focus).toHaveBeenCalledWith({ preventScroll: true })
    expect(control.scrollIntoView).toHaveBeenCalledWith({ block: 'center' })
  })

  it('does nothing when no control is invalid', () => {
    expect(focusFirstInvalidControl({ querySelector: () => null } as never)).toBe(false)
    expect(focusFirstInvalidControl(null)).toBe(false)
  })
})

describe('saveAll failure pointer', () => {
  it('reveals and focuses only the first failing card, in page order, after every card has saved', async () => {
    const order: string[] = []
    const reveal = vi.fn(async (id: string) => { order.push(`reveal:${id}`) })
    const registry = withRegistry({ reveal })
    const failing = (id: string) => entry(id, {
      dirty: true,
      submit: vi.fn(async () => { order.push(`submit:${id}`) }),
      focusFailure: vi.fn(() => { order.push(`focus:${id}`); return true }),
    })
    const ok = entry('ok', { dirty: true })
    const a = failing('a')
    const b = failing('b')
    registry.register(ok)
    registry.register(a)
    registry.register(b)
    a.failed = true
    b.failed = true
    await registry.saveAll()
    expect(order).toEqual(['submit:a', 'submit:b', 'reveal:a', 'focus:a'])
    expect(b.focusFailure).not.toHaveBeenCalled()
  })

  it('points nowhere when every card saved', async () => {
    const reveal = vi.fn()
    const registry = withRegistry({ reveal })
    const card = entry('a', { dirty: true })
    registry.register(card)
    await registry.saveAll()
    expect(reveal).not.toHaveBeenCalled()
    expect(card.focusFailure).not.toHaveBeenCalled()
  })
})

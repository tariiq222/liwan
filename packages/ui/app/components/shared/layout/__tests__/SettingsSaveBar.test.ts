import { defineComponent, h, nextTick, reactive } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import * as settingsSave from '../../../../composables/useSettingsSave'
import type { SettingsSaveEntry } from '../../../../composables/useSettingsSave'
import { DEFAULT_STUBS, loadShared } from '../../../../../test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer, type HostNode } from '../../../../../test/helpers/hostRenderer'

// The component imports the composable by its own specifier, so the test hands it the same module instance the page
// root provides from: that is what makes provide/inject meet.
const modules = { '../../../composables/useSettingsSave': settingsSave }
const messages = { 'app.unsavedCount': 'Unsaved changes: {n}' }
const Bar = loadShared('SettingsSaveBar', { modules, messages })
const BarBeforeHydration = loadShared('SettingsSaveBar', { modules, messages, hydrated: false })

function entry(patch: Partial<SettingsSaveEntry> = {}): SettingsSaveEntry {
  return reactive({ id: 'card', editable: true, dirty: true, saving: false, conflict: false, failed: false, submit: vi.fn(async () => undefined), focusFailure: vi.fn(() => true), revert: vi.fn(), ...patch })
}

/** Mounts the bar under a root that provides a settings page registry, as SharedSettingsPage does. */
function mountBar(entries: SettingsSaveEntry[], hydrated = true): HostNode {
  const bar = hydrated ? Bar : BarBeforeHydration
  const Page = defineComponent({
    setup() {
      const registry = settingsSave.provideSettingsSave()
      for (const candidate of entries) registry.register(candidate)
      return () => h(bar)
    },
  })
  const app = hostRenderer.createApp(Page)
  for (const [name, stub] of Object.entries(DEFAULT_STUBS)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  return host
}

const byTestId = (host: HostNode, id: string) => findNode(host, node => node.props['data-testid'] === id)

describe('SharedSettingsSaveBar', () => {
  it('draws nothing for a view-only page: no saved status and no disabled save button', () => {
    const host = mountBar([entry({ editable: false, dirty: false })])
    expect(byTestId(host, 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(host, 'settings-saved-bar-save')).toBeUndefined()
  })

  it('keeps Revert working on a failed bar after the value was typed back or a default confirmation failed', async () => {
    for (const patch of [{ dirty: false, failed: true }, { dirty: false, defaultPending: true, failed: true }]) {
      const card = entry(patch)
      const host = mountBar([card])
      const revert = byTestId(host, 'settings-save-bar-revert')!
      expect(revert.props.disabled).toBeFalsy()
      const click = revert.props.onClick as () => void
      click()
      await nextTick()
      expect(card.revert).toHaveBeenCalledTimes(1)
    }
  })

  it('shows a quiet status with a disabled save button until a card changes', async () => {
    const card = entry({ dirty: false })
    const host = mountBar([card])
    const saved = byTestId(host, 'settings-saved-bar')!
    expect(findNode(saved, node => node.text === 'app.allSaved')).toBeTruthy()
    expect(findNode(saved, node => node.text === 'app.saveHint')).toBeUndefined()
    expect(byTestId(host, 'settings-saved-bar-save')!.props.disabled).toBe(true)
    expect(byTestId(host, 'settings-save-bar-revert')).toBeUndefined()
    expect(byTestId(host, 'settings-save-bar')).toBeUndefined()
    card.dirty = true
    await nextTick()
    expect(byTestId(host, 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(host, 'settings-save-bar')).toBeTruthy()
  })

  it('does not claim saved or defaults-pending status before hydration, without cards, during a failure, or while defaults are pending', () => {
    expect(byTestId(mountBar([]), 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(mountBar([entry({ dirty: false })], false), 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(mountBar([entry({ dirty: false, defaultPending: true })], false), 'settings-defaults-bar')).toBeUndefined()
    expect(byTestId(mountBar([entry({ dirty: false, defaultPending: true })], false), 'settings-save-bar-confirm-default')).toBeUndefined()
    expect(byTestId(mountBar([entry({ dirty: false, failed: true })]), 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(mountBar([entry({ dirty: false, defaultPending: true })]), 'settings-saved-bar')).toBeUndefined()
  })

  it('shows a non-sticky default-confirmation bar with an enabled primary confirm button when defaults are pending', async () => {
    const card = entry({ dirty: false, defaultPending: true })
    const host = mountBar([card])

    const defaultsBar = byTestId(host, 'settings-defaults-bar')!
    expect(defaultsBar).toBeTruthy()
    expect(byTestId(host, 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(host, 'settings-save-bar')).toBeUndefined()
    expect(defaultsBar.props.class).toContain('bg-default')
    expect(defaultsBar.props.class).toContain('ring-default')
    expect(defaultsBar.props.class).not.toContain('sticky')
    expect(defaultsBar.props.class).not.toContain('z-10')
    expect(defaultsBar.props.class).not.toContain('bg-inverted')
    expect(defaultsBar.props['data-slot']).toBe('settings-save-bar')
    expect(findNode(defaultsBar, node => node.props.name === 'i-lucide-info' && String(node.props.class).includes('text-info'))).toBeTruthy()
    expect(findNode(defaultsBar, node => node.text === 'app.defaultsPending')).toBeTruthy()
    expect(findNode(defaultsBar, node => node.text === 'app.allSaved')).toBeUndefined()

    const confirmBtn = byTestId(host, 'settings-save-bar-confirm-default')!
    expect(confirmBtn).toBeTruthy()
    expect(confirmBtn.props.color).toBe('primary')
    expect(confirmBtn.props.variant).toBe('solid')
    expect(confirmBtn.props.label).toBe('app.confirmDefault')
    expect(confirmBtn.props.disabled).toBe(false)

    await (confirmBtn.props.onClick as () => Promise<void>)()
    expect(card.submit).toHaveBeenCalledTimes(1)

    card.defaultPending = false
    await nextTick()
    expect(byTestId(host, 'settings-defaults-bar')).toBeUndefined()
    expect(byTestId(host, 'settings-saved-bar')).toBeTruthy()
  })

  it('switches from default-confirmation bar to sticky save bar on edit or failure, and waits for hydration before showing defaults', async () => {
    const early = mountBar([entry({ dirty: false, defaultPending: true })], false)
    expect(byTestId(early, 'settings-saved-bar')).toBeUndefined()
    expect(byTestId(early, 'settings-defaults-bar')).toBeUndefined()
    expect(byTestId(early, 'settings-save-bar-confirm-default')).toBeUndefined()

    const card = entry({ dirty: false, defaultPending: true })
    const host = mountBar([card])
    expect(byTestId(host, 'settings-defaults-bar')).toBeTruthy()
    expect(byTestId(host, 'settings-save-bar-confirm-default')!.props.disabled).toBe(false)

    card.dirty = true
    await nextTick()
    expect(byTestId(host, 'settings-defaults-bar')).toBeUndefined()
    expect(byTestId(host, 'settings-save-bar-confirm-default')).toBeUndefined()
    expect(byTestId(host, 'settings-save-bar')).toBeTruthy()

    const failedHost = mountBar([entry({ dirty: false, defaultPending: true, failed: true })])
    expect(byTestId(failedHost, 'settings-defaults-bar')).toBeUndefined()
    expect(byTestId(failedHost, 'settings-save-bar')).toBeTruthy()
    expect(findNode(failedHost, node => node.text === 'app.saveSomeFailed')).toBeTruthy()
  })

  it('stays in document flow while saved and sticks to the viewport while dirty, saving or failed', () => {
    const saved = byTestId(mountBar([entry({ dirty: false })]), 'settings-saved-bar')!
    expect(saved.props.class).toContain('bg-default')
    expect(saved.props.class).toContain('ring-default')
    expect(saved.props.class).not.toContain('sticky')
    expect(saved.props.class).not.toContain('z-10')
    expect(saved.props.class).not.toContain('--shell-tabbar-height')
    expect(saved.props.class).not.toContain('md:bottom-4')

    for (const patch of [{ dirty: true }, { dirty: false, saving: true }, { dirty: false, failed: true }]) {
      const bar = byTestId(mountBar([entry(patch)]), 'settings-save-bar')!
      expect(bar.props.class).toContain('sticky')
      expect(bar.props.class).toContain('z-10')
      expect(bar.props.class).toContain('--shell-tabbar-height')
      expect(bar.props.class).toContain('md:bottom-4')
    }
  })

  it('shows the count, a revert button and a save button on the page bar', () => {
    const host = mountBar([entry({ id: 'a' }), entry({ id: 'b' })])
    const bar = byTestId(host, 'settings-save-bar')!
    expect(bar).toBeTruthy()
    // Clear of the phone tab bar (68px + safe area, z-70) instead of sitting under it at 16px.
    expect(bar.props.class).toContain('sticky')
    expect(bar.props.class).toContain('z-10')
    expect(bar.props.class).toContain('--shell-tabbar-height')
    expect(bar.props.class).toContain('md:bottom-4')
    expect(bar.props.class).toContain('rounded-surface')
    expect(bar.props.class).toContain('bg-inverted')
    expect(bar.props.class).toContain('text-inverted')
    expect(bar.props.role).toBe('region')
    expect(bar.props['aria-label']).toBe('app.saveBar')
    expect(findNode(host, node => node.text === 'Unsaved changes: 2')).toBeTruthy()
    expect(byTestId(host, 'settings-save-bar-revert')).toBeTruthy()
    expect(byTestId(host, 'settings-save-bar-save')).toBeTruthy()
  })

  it('keeps one polite live region mounted, filled while the bar shows and empty once it hides', async () => {
    const card = entry({ id: 'a' })
    const host = mountBar([card])
    const live = () => byTestId(host, 'settings-save-bar-announcement')!
    expect(live().props['aria-live']).toBe('polite')
    expect(live().props.class).toContain('sr-only')
    expect(findNode(live(), node => node.text === 'Unsaved changes: 1')).toBeTruthy()
    // The visible sentence is not a live region, so the count is not read twice.
    const bar = byTestId(host, 'settings-save-bar')!
    expect(findNode(bar, node => node.props['aria-live'] !== undefined)).toBeUndefined()

    card.dirty = false
    await nextTick()
    expect(byTestId(host, 'settings-save-bar')).toBeUndefined()
    expect(live()).toBeTruthy()
    expect(findNode(live(), node => node.text === 'Unsaved changes: 0')).toBeUndefined()
  })

  it('exposes the stable slot hook and a visible focus ring on both buttons', () => {
    const host = mountBar([entry()])
    expect(byTestId(host, 'settings-save-bar')!.props['data-slot']).toBe('settings-save-bar')
    for (const id of ['settings-save-bar-revert', 'settings-save-bar-save']) {
      const cls = byTestId(host, id)!.props.class as string
      expect(cls).toContain('focus-visible:outline-default')
      expect(cls).toContain('focus-visible:outline-2')
      expect(cls).toContain('focus-visible:outline-offset-2')
    }
  })

  it('reports a failed card instead of the count', () => {
    const host = mountBar([entry({ id: 'a', failed: true }), entry({ id: 'b' })])
    expect(findNode(host, node => node.text === 'app.saveSomeFailed')).toBeTruthy()
  })

  it('saves and reverts every edited card from the two buttons', async () => {
    const first = entry({ id: 'a' })
    const second = entry({ id: 'b' })
    const host = mountBar([first, second])

    await (byTestId(host, 'settings-save-bar-save')!.props.onClick as () => Promise<void>)()
    expect(first.submit).toHaveBeenCalledTimes(1)
    expect(second.submit).toHaveBeenCalledTimes(1)

    ;(byTestId(host, 'settings-save-bar-revert')!.props.onClick as () => void)()
    expect(first.revert).toHaveBeenCalledTimes(1)
    expect(second.revert).toHaveBeenCalledTimes(1)
  })

  it('disables both buttons until hydration and while a card saves', () => {
    const early = mountBar([entry()], false)
    expect(byTestId(early, 'settings-save-bar-save')!.props.disabled).toBe(true)
    expect(byTestId(early, 'settings-save-bar-revert')!.props.disabled).toBe(true)

    const saving = mountBar([entry({ saving: true })])
    expect(byTestId(saving, 'settings-save-bar-save')!.props.disabled).toBe(true)
    expect(byTestId(saving, 'settings-save-bar-revert')!.props.disabled).toBe(true)
  })
})

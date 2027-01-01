import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { effectScope, nextTick, reactive, ref } from 'vue'
import { withManifests } from '../../modules/manifests'
import type { AppManifest } from '../../modules/types'
import { assistantContext, assistantSidebarView, isSurfacePath, useAssistantSheet } from '../useAssistantSheet'

const surface = { capability: 'ai.use', labelKey: 'ai.sheet.label', to: '/ai', load: async () => ({ default: {} }) }
const surfaceWithSidebar = { ...surface, loadSidebar: async () => ({ default: {} }) }
const assistantManifest = { id: 'ai', feature: 'ai.enabled', routePrefixes: ['/ai'], rail: [], nav: [], assistant: surface } as unknown as AppManifest
const projects = { id: 'pmo', feature: 'pmo.enabled', routePrefixes: ['/projects'], rail: [], nav: [], routeScopes: [{ kind: 'project', idFromPath: (path: string) => /^\/projects\/(\d+)/.exec(path)?.[1] ? Number(/^\/projects\/(\d+)/.exec(path)![1]) : null }] } as unknown as AppManifest
const entitled = { capabilities: ['ai.use'], platform: { readable_features: ['ai.enabled'], writable_features: ['ai.enabled'] } }

describe('isSurfacePath', () => {
  it.each(['/ai', '/ai/', '/ai/history'])('%s is the assistant page', path => expect(isSurfacePath(path, '/ai')).toBe(true))
  it.each(['/', '/aiding', '/projects/ai'])('%s is not', path => expect(isSurfacePath(path, '/ai')).toBe(false))
})

describe('assistantContext', () => {
  it('names the record the path lives inside, else the rail module', () => {
    withManifests([projects], () => {
      expect(assistantContext('/projects/12/tasks', 'projects')).toBe('project:12')
      expect(assistantContext('/hr', 'hr')).toBe('hr')
    })
  })
  it.each(['home', 'settings'])('says nothing on the foundation module %s', (id) => {
    expect(assistantContext('/x', id)).toBeNull()
  })
  it('says nothing for a module id the page would not accept', () => {
    expect(assistantContext('/x', null)).toBeNull()
    expect(assistantContext('/x', 'Not-A-Page')).toBeNull()
  })
})

describe('assistantSidebarView', () => {
  it('returns null when the surface declares no sidebar loader, and caches one async component when it does', () => {
    expect(assistantSidebarView(surface)).toBeNull()
    const first = assistantSidebarView(surfaceWithSidebar)
    expect(first).not.toBeNull()
    expect(assistantSidebarView(surfaceWithSidebar)).toBe(first)
  })
})

describe('useAssistantSheet', () => {
  const state = new Map<string, ReturnType<typeof ref>>()
  let route: { path: string; fullPath?: string }
  let me: ReturnType<typeof ref>
  let navigateToMock: ReturnType<typeof vi.fn>

  function setup(manifests: AppManifest[] = [assistantManifest]) {
    const scope = effectScope()
    return scope.run(() => withManifests(manifests, () => useAssistantSheet()))!
  }
  const element = () => ({ focus: vi.fn(), isConnected: true }) as unknown as HTMLElement
  // The gate reads the manifests lazily, so every read happens inside the override.
  const read = <T>(manifests: AppManifest[], fn: () => T) => withManifests(manifests, fn)

  beforeEach(() => {
    state.clear()
    route = reactive({ path: '/projects', fullPath: '/projects' })
    me = ref(entitled)
    navigateToMock = vi.fn(async (target: string) => {
      const [path = '/'] = target.split(/[?#]/)
      route.path = path
      route.fullPath = target
    })
    vi.stubGlobal('useRoute', () => route)
    vi.stubGlobal('useMe', () => ({ me }))
    vi.stubGlobal('navigateTo', navigateToMock)
    vi.stubGlobal('useState', (key: string, init: () => unknown) => {
      if (!state.has(key)) state.set(key, ref(init()))
      return state.get(key)
    })
  })
  afterEach(() => vi.unstubAllGlobals())

  it('renders nothing without a declared surface', () => {
    const sheet = setup([projects])
    expect(read([projects], () => sheet.surface.value)).toBeUndefined()
    expect(read([projects], () => sheet.showButton.value)).toBe(false)
  })

  it('renders nothing without the capability, or without the application feature', () => {
    const sheet = setup()
    me.value = { capabilities: [], platform: entitled.platform }
    expect(read([assistantManifest], () => sheet.showButton.value)).toBe(false)
    me.value = { capabilities: ['ai.use'], platform: { readable_features: [], writable_features: [] } }
    expect(read([assistantManifest], () => sheet.showButton.value)).toBe(false)
    me.value = entitled
    expect(read([assistantManifest], () => sheet.showButton.value)).toBe(true)
  })

  it('opens and closes through the one slide-over state, and shows only for its own panel', () => {
    const sheet = setup()
    read([assistantManifest], () => {
      sheet.toggle(element())
      expect(sheet.shown.value).toBe(true)
      expect(state.get('slide-over')!.value).toBe('assistant')
      sheet.close()
      expect(sheet.shown.value).toBe(false)
    })
    state.get('slide-over')!.value = 'notifications'
    read([assistantManifest], () => {
      expect(sheet.shown.value).toBe(false)
      sheet.close()
    })
    expect(state.get('slide-over')!.value).toBe('notifications')
  })

  it('returns focus to the opener on close, and not when asked not to', async () => {
    const sheet = setup()
    const opener = element()
    read([assistantManifest], () => { sheet.toggle(opener); sheet.close() })
    await nextTick()
    expect(opener.focus).toHaveBeenCalledOnce()
    const other = element()
    read([assistantManifest], () => { sheet.toggle(other); sheet.close({ restoreFocus: false }) })
    await nextTick()
    expect(other.focus).not.toHaveBeenCalled()
  })

  it('hides the panel on the assistant page without losing the button rule', () => {
    const sheet = setup()
    read([assistantManifest], () => { sheet.toggle(element()); route.path = '/ai' })
    expect(read([assistantManifest], () => sheet.onSurfacePage.value)).toBe(true)
    expect(read([assistantManifest], () => sheet.shown.value)).toBe(false)
    expect(read([assistantManifest], () => sheet.showButton.value)).toBe(false)
  })

  it('links to the full page carrying the current record as context', () => {
    const sheet = setup()
    route.path = '/projects/12/tasks'
    expect(read([assistantManifest, projects], () => sheet.fullPageTo('projects'))).toEqual({ path: '/ai', query: { context: 'project:12' } })
    route.path = '/hr'
    expect(read([assistantManifest, projects], () => sheet.fullPageTo(null))).toEqual({ path: '/ai' })
  })

  it('queues a contextual prompt when opened via openWithPrompt and clears it on consumePrompt or close', () => {
    const sheet = setup()
    read([assistantManifest], () => {
      sheet.openWithPrompt('  ما مهامي المتأخرة؟  ', element())
      expect(sheet.shown.value).toBe(true)
      expect(sheet.pendingPrompt.value).toBe('ما مهامي المتأخرة؟')
      expect(sheet.consumePrompt()).toBe('ما مهامي المتأخرة؟')
      expect(sheet.pendingPrompt.value).toBeNull()

      // Closing while an unconsumed prompt is still queued clears it so reopening later never auto-submits it.
      sheet.openWithPrompt('تابع مهمة متأخرة', element())
      expect(sheet.pendingPrompt.value).toBe('تابع مهمة متأخرة')
      sheet.close()
      expect(sheet.shown.value).toBe(false)
      expect(sheet.pendingPrompt.value).toBeNull()

      // Switching to another slide-over panel or navigating to /ai also clears any unconsumed prompt.
      sheet.openWithPrompt('لخّص اجتماعات اليوم', element())
      expect(sheet.pendingPrompt.value).toBe('لخّص اجتماعات اليوم')
      state.get('slide-over')!.value = 'notifications'
      expect(sheet.shown.value).toBe(false)
      expect(sheet.pendingPrompt.value).toBeNull()

      sheet.openWithPrompt('راجع المشاريع', element())
      expect(sheet.pendingPrompt.value).toBe('راجع المشاريع')
      route.path = '/ai'
      expect(sheet.shown.value).toBe(false)
      expect(sheet.pendingPrompt.value).toBeNull()
    })
  })

  it('tracks the last non-AI path (ignoring /ai and /login) and returns to it in docked mode with trigger focus handoff', async () => {
    const trigger = element()
    const querySelector = vi.fn((selector: string) => (selector === '[data-testid="assistant-button"]' ? trigger : null))
    vi.stubGlobal('document', { querySelector, activeElement: null, body: {} })

    route.path = '/finance/invoices'
    route.fullPath = '/finance/invoices?status=open'
    const sheet = setup()
    await read([assistantManifest], async () => {
      expect(sheet.lastNonAiPath.value).toBe('/finance/invoices?status=open')

      route.path = '/ai'
      route.fullPath = '/ai?context=finance'
      await nextTick()
      expect(sheet.lastNonAiPath.value).toBe('/finance/invoices?status=open')

      route.path = '/login'
      route.fullPath = '/login?next=/ai'
      await nextTick()
      expect(sheet.lastNonAiPath.value).toBe('/finance/invoices?status=open')

      route.path = '/ai/memory'
      route.fullPath = '/ai/memory'
      await nextTick()
      expect(sheet.lastNonAiPath.value).toBe('/finance/invoices?status=open')

      await sheet.returnToDocked()
      expect(navigateToMock).toHaveBeenCalledWith('/finance/invoices?status=open')
      expect(querySelector).toHaveBeenCalledWith('[data-testid="assistant-button"]')
      expect(state.get('slide-over')!.value).toBe('assistant')
      expect(sheet.shown.value).toBe(true)

      // Closing the docked panel restores focus to the top-bar assistant button.
      sheet.close()
      await nextTick()
      expect(trigger.focus).toHaveBeenCalledOnce()
    })
  })

  it('resets lastNonAiPath when identity changes on company switch, user switch, or logout', async () => {
    me.value = { ...entitled, id: 1, company: { id: 10 } }
    route.path = '/projects/42'
    route.fullPath = '/projects/42?tab=tasks'
    const sheet = setup()
    await read([assistantManifest], async () => {
      expect(sheet.lastNonAiPath.value).toBe('/projects/42?tab=tasks')

      route.path = '/ai'
      route.fullPath = '/ai'
      await nextTick()
      expect(sheet.lastNonAiPath.value).toBe('/projects/42?tab=tasks')

      // Switching company resets the stored return path so the new company never inherits the previous one.
      me.value = { ...entitled, id: 1, company: { id: 20 } }
      expect(sheet.lastNonAiPath.value).toBe('/')

      // Switching user also resets it.
      route.path = '/hr'
      route.fullPath = '/hr'
      await nextTick()
      expect(sheet.lastNonAiPath.value).toBe('/hr')
      route.path = '/ai'
      route.fullPath = '/ai'
      await nextTick()
      me.value = { ...entitled, id: 2, company: { id: 20 } }
      expect(sheet.lastNonAiPath.value).toBe('/')

      // Logging out clears it as well.
      route.path = '/finance'
      route.fullPath = '/finance'
      await nextTick()
      expect(sheet.lastNonAiPath.value).toBe('/finance')
      route.path = '/ai'
      route.fullPath = '/ai'
      await nextTick()
      me.value = null
      expect(sheet.lastNonAiPath.value).toBe('/')
    })
  })
})

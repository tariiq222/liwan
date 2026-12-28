import { afterEach, describe, expect, it, vi } from 'vitest'
import { computed, createRenderer, h, inject, provide, reactive, ref, type InjectionKey, type Ref } from 'vue'
import * as shellModel from '../useShellModel'
import * as applicationModel from '../useApplicationNavigation'
import * as modules from '../nav/shellModules'
import type { AccessIdentity } from '../../utils/accessPolicy'

// Counts arrive through Vue Query in production; this test exercises their downstream menu projection.
const counts = vi.hoisted(() => ({ current: {} as Record<string, number | undefined> }))
vi.mock('../useSidebarCounts', () => ({ useSidebarCounts: () => computed(() => counts.current) }))

type Identity = Exclude<AccessIdentity, null | undefined> & { id: number; company: { id: number } }
const identityKey: InjectionKey<Ref<Identity | undefined>> = Symbol('test-identity')
const routeKey: InjectionKey<ReturnType<typeof route>> = Symbol('test-route')
const stateKey: InjectionKey<Map<string, Ref<unknown>>> = Symbol('test-state')
const route = () => reactive({ path: '/meetings', fullPath: '/meetings', query: {} as Record<string, string>, params: {}, hash: '' })
const identity = (id = 7): Identity => ({ id, company: { id: 1 }, capabilities: ['liwan.internal', 'meetings.read', 'operations.requests.read'] })
const renderer = createRenderer<Record<string, unknown>, Record<string, unknown>>({
  createElement: () => ({}), createText: () => ({}), createComment: () => ({}),
  insert: () => {}, remove: () => {}, setText: () => {}, setElementText: () => {}, patchProp: () => {},
  parentNode: () => null, nextSibling: () => null,
})
const cleanup: Array<() => void> = []

function mount(shared = true) {
  const me = ref<Identity | undefined>(identity())
  const currentRoute = route()
  const state = new Map<string, Ref<unknown>>()
  const shells: ReturnType<typeof shellModel.useShellModel>[] = []
  const menus: ReturnType<typeof applicationModel.useApplicationNavigation>[] = []
  vi.stubGlobal('computed', computed)
  vi.stubGlobal('useRoute', () => inject(routeKey)!)
  vi.stubGlobal('useMe', () => ({ me: inject(identityKey)! }))
  vi.stubGlobal('useHydrated', () => ref(true))
  vi.stubGlobal('useSettingsActivePart', () => ref(null))
  vi.stubGlobal('useCookie', () => ref(null))
  vi.stubGlobal('useState', (key: string, initial: () => unknown) => {
    const values = inject(stateKey)!
    if (!values.has(key)) values.set(key, ref(initial()))
    return values.get(key)!
  })
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const Consumer = { setup() {
    shells.push(shellModel.useShellModel())
    menus.push(applicationModel.useApplicationNavigation())
    return () => null
  } }
  const Provider = { setup() {
    if (shared) {
      const shell = shellModel.provideShellModel()
      applicationModel.provideApplicationNavigation(shell)
    }
    // This host has no sibling traversal; a single element also lets unmount dispose both consumers safely.
    return () => h('div', [h(Consumer), h(Consumer)])
  } }
  const app = renderer.createApp({ setup() {
    provide(identityKey, me)
    provide(routeKey, currentRoute)
    provide(stateKey, state)
    return () => h(Provider)
  } })
  app.mount({})
  cleanup.push(() => app.unmount())
  return { me, route: currentRoute, state, shells, menus }
}

afterEach(() => {
  cleanup.splice(0).forEach(unmount => unmount())
  vi.restoreAllMocks()
  vi.unstubAllGlobals()
  counts.current = {}
})

describe('layout-scoped shell projections', () => {
  it('filters the visible applications once for the layout and reuses the active menu on navigation', () => {
    const visible = vi.spyOn(modules, 'visibleShellModules')
    const { shells, menus, route } = mount()
    for (let index = 0; index < 2; index++) {
      expect(shells[index]!.rail.value.all.map(item => item.id)).toContain('meetings')
      expect(menus[index]!.item.value?.id).toBe('meetings')
    }
    expect(visible).toHaveBeenCalledTimes(1)
    expect(menus[0]!.item.value).toBe(menus[1]!.item.value)
    route.path = route.fullPath = '/operations'
    expect(menus[0]!.item.value?.id).toBe('operations')
    expect(menus[0]!.item.value).toBe(menus[1]!.item.value)
    expect(visible).toHaveBeenCalledTimes(1)
  })

  it('updates shared pins, selected sections, counts and recent records without retaining another session', () => {
    counts.current = reactive({ meetings: 3 })
    const { shells, menus, me, route, state } = mount()
    const first = shells[0]!
    expect(first.pinned.value.map(item => item.id)).toContain('meetings')
    first.railPins.toggle('meetings')
    expect(shells[1]!.pinned.value.map(item => item.id)).not.toContain('meetings')
    expect(menus[1]!.item.value?.sections.flatMap(section => section.items).find(item => item.id === 'meetings')?.count).toBe(3)
    counts.current.meetings = 8
    expect(menus[0]!.item.value?.sections.flatMap(section => section.items).find(item => item.id === 'meetings')?.count).toBe(8)
    route.path = route.fullPath = '/meetings/calendar'
    expect(menus[1]!.item.value?.sections.flatMap(section => section.items).filter(item => item.active).map(item => item.id)).toEqual(['meeting-calendar'])
    state.get('recent-records-meeting')!.value = { owner: '1:7', items: [{ id: 4, name: 'Private meeting' }] }
    expect(menus[0]!.item.value?.sections.flatMap(section => section.items).some(item => item.label === 'Private meeting')).toBe(true)
    me.value = identity(8)
    expect(shells[1]!.pinned.value.map(item => item.id)).toContain('meetings')
    expect(menus[1]!.item.value?.sections.flatMap(section => section.items).some(item => item.label === 'Private meeting')).toBe(false)
    me.value!.capabilities = ['liwan.internal']
    expect(shells[1]!.rail.value.all.map(item => item.id)).not.toContain('meetings')
    expect(menus[0]!.item.value).toBeNull()
    expect(first.contextLinks.value).toEqual([])
  })

  it('keeps simultaneous layouts independent through revocation and logout', () => {
    const first = mount()
    const second = mount()
    expect(first.shells[0]!.rail.value.all.map(item => item.id)).toContain('meetings')
    first.me.value = undefined
    expect(first.shells[0]!.rail.value.all.map(item => item.id)).not.toContain('meetings')
    expect(first.menus[0]!.item.value).toBeNull()
    expect(second.shells[0]!.rail.value.all.map(item => item.id)).toContain('meetings')
    expect(second.menus[0]!.item.value?.id).toBe('meetings')
  })

  it('continues to derive shell and application menus without a layout provider', () => {
    const { shells, menus, me } = mount(false)
    expect(menus[0]!.item.value?.id).toBe('meetings')
    me.value!.capabilities = ['liwan.internal']
    expect(shells[1]!.rail.value.all.map(item => item.id)).not.toContain('meetings')
    expect(menus[1]!.item.value).toBeNull()
  })
})

import type { RouteLocationRaw } from 'vue-router'
import { hasInjectionContext, inject, provide, type InjectionKey } from 'vue'
import { useShellNavigation } from './useShellNavigation'
import { visibleShellModules, type ShellContextLink } from './nav/shellModules'
import { createLinkTo } from './nav/createActions'
import { railModel } from './nav/sidebarModel'
import { pinnedApplications } from './nav/railPins'
import { useRailPins } from './useRailPins'
import { postLoginPath } from '../utils/accessPolicy'

type ShellModel = ReturnType<typeof createShellModel>
const shellModelKey: InjectionKey<ShellModel> = Symbol('shell-model')

/** The layout owns this projection; descendants share its live route, identity and pins. */
export function provideShellModel(): ShellModel {
  const model = createShellModel()
  provide(shellModelKey, model)
  return model
}

/** Standalone consumers derive their own model when no shell layout is mounted. */
export function useShellModel() {
  return (hasInjectionContext() ? inject(shellModelKey, null) : null) ?? createShellModel()
}

/** Everything the shell renders, derived from the route, the identity and the manifests. */
function createShellModel() {
  const route = useRoute()
  const { me } = useMe()
  const { activeModule, contextLinks } = useShellNavigation(me)
  const rail = computed(() => railModel(visibleShellModules(me.value)))
  const railPins = useRailPins(() => rail.value.applications.map(item => item.id))
  /** The «تطبيقاتي» list: the fixed entries around the pinned applications. */
  const pinned = computed(() => pinnedApplications(rail.value, railPins.pins.value))
  const homePath = computed(() => postLoginPath(me.value, undefined))

  function createTo(link: Pick<ShellContextLink, 'id' | 'to'>): RouteLocationRaw {
    return createLinkTo(link, { path: route.path, fullPath: route.fullPath, query: route.query, params: route.params })
  }

  return { activeModule, rail, pinned, railPins, homePath, contextLinks, identity: me, createTo }
}

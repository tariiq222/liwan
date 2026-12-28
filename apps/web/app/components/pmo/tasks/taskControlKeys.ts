import type { VNode } from 'vue'

type ControlSite = 'state' | 'priority' | 'mobile-state' | 'mobile-priority'

/** Per-table pins: a mounted control owns mutation observers and must survive a locale change. */
export function createTaskControlKeys() {
  const mounted = new Map<string, { key: string; component: VNode['component'] }>()
  const identity = (site: ControlSite, taskId: number) => `${site}-${taskId}`
  return {
    key(site: ControlSite, taskId: number, locale: string): string {
      const id = identity(site, taskId)
      return mounted.get(id)?.key ?? `${id}-${locale}`
    },
    mounted(site: ControlSite, taskId: number, vnode: VNode) {
      if (typeof vnode.key === 'string' && vnode.component) {
        mounted.set(identity(site, taskId), { key: vnode.key, component: vnode.component })
      }
    },
    unmounted(site: ControlSite, taskId: number, vnode: VNode) {
      const id = identity(site, taskId)
      if (mounted.get(id)?.component === vnode.component) mounted.delete(id)
    },
  }
}

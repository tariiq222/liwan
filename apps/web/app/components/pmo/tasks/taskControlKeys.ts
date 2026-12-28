import type { VNode } from 'vue'

type ControlSite = 'state' | 'priority' | 'mobile-state' | 'mobile-priority'

/** Per-table pins: a mounted control owns mutation observers and must survive a locale change. */
export function createTaskControlKeys() {
  const mounted = new Map<string, { key: string; component: VNode['component'] }>()
  const identity = (site: ControlSite, taskId: number) => `${site}-${taskId}`
  const vnodeIdentity = (vnode: VNode) => typeof vnode.key === 'string' ? vnode.key.slice(0, vnode.key.lastIndexOf(':')) : null
  return {
    key(site: ControlSite, taskId: number, locale: string): string {
      const id = identity(site, taskId)
      return mounted.get(id)?.key ?? `${id}:${locale}`
    },
    mounted(vnode: VNode) {
      const id = vnodeIdentity(vnode)
      if (id && typeof vnode.key === 'string' && vnode.component) {
        mounted.set(id, { key: vnode.key, component: vnode.component })
      }
    },
    unmounted(vnode: VNode) {
      const id = vnodeIdentity(vnode)
      if (id && mounted.get(id)?.component === vnode.component) mounted.delete(id)
    },
  }
}

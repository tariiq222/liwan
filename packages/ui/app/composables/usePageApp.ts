import type { MaybeRefOrGetter } from 'vue'
import { computed, inject, provide, readonly, ref, toValue, type InjectionKey, type Ref } from 'vue'

/*
 * The application behind the current page: the shell publishes its icon, name, tagline and landing page; the page
 * header draws the tile before the title and starts the trail with the application, so no page repeats them. Outside a shell nothing is published.
 */

/**
 * `id` is the rail id; `tileAppId` overrides the colour scope of the 48px header tile (e.g. an application's settings
 * page carries `id: 'settings'` and `tileAppId: 'hr'`); `label` and `to` name the application and its landing page:
 * the first step of the header trail; `tagline` is the one line under the page title; `hideMobileRootTrail` marks a
 * module whose mobile shell bar already replaces a single root eyebrow.
 */
export interface PageApp {
  icon: string
  id?: string
  tileAppId?: string
  label?: string
  to?: string
  tagline?: string
  hideMobileRootTrail?: boolean
}

const PAGE_APP: InjectionKey<Readonly<Ref<PageApp | null>>> = Symbol('liwan-page-app')
const NO_APP: Readonly<Ref<PageApp | null>> = readonly(ref<PageApp | null>(null))

/** The shell publishes the icon, name and landing page of the application that owns the current route. */
export function providePageApp(value: MaybeRefOrGetter<PageApp | null>) {
  provide(PAGE_APP, readonly(computed(() => toValue(value))))
}

/** The current application, null outside a shell. */
export function usePageApp(): Readonly<Ref<PageApp | null>> {
  return inject(PAGE_APP, NO_APP)
}

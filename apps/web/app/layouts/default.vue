<script setup lang="ts">
import AppDrawer from '@/components/shell/AppDrawer.vue'
import AppSidebar from '@/components/shell/AppSidebar.vue'
import AppTabBar from '@/components/shell/AppTabBar.vue'
import AppTopBar from '@/components/shell/AppTopBar.vue'
import SettingsMobileNav from '@/components/settings/SettingsMobileNav.vue'
import SetupWizardModal from '@/components/setup/SetupWizardModal.vue'
import ShellNoticeBar from '@/components/shell/ShellNoticeBar.vue'
import SlideOverHost from '@/components/shell/SlideOverHost.vue'
import { appScopeFor } from '@/utils/appScope'
import { shellDocumentTitle } from '@/utils/documentTitle'
import { shellBreadcrumb } from '@/composables/nav/breadcrumb'
import { useAssistantSheet } from '@/composables/useAssistantSheet'
import { useCallChipHost } from '@/composables/useCallChipHost'
import { provideShellModel } from '@/composables/useShellModel'
import { provideApplicationNavigation } from '@/composables/useApplicationNavigation'
import { useSetupWizard } from '@/composables/setup/useSetupWizard'
import { useShellNotice } from '@/composables/useShellNotice'
import { usePageHeaderTitle } from '@liwan/ui/app/composables/usePageHeader'
import { providePageTrail } from '@liwan/ui/app/composables/usePageTrail'
import { providePageApp } from '@liwan/ui/app/composables/usePageApp'
const route = useRoute()
const { t, te } = useI18n()
const hydrated = useHydrated()
const shell = provideShellModel()
const { rail, activeModule, identity } = shell
provideApplicationNavigation(shell)
const { branding } = useBranding()
const routeError = useError()
const assistant = useAssistantSheet()
useCallChipHost()
// The one shell notice (a demo's countdown, or payment suspended, seat read-only, overdue, trial, cancellation, lock): the selection is `useShellNotice`.
const { notice, dismiss } = useShellNotice()
const { openWizard, open: setupWizardOpen } = useSetupWizard()
// The phone drawer opens from the tab bar's last tab and holds the sidebar content.
const drawerOpen = ref(false)
const pageTitle = usePageHeaderTitle()
// The trail belongs to the page header (DESIGN.md §3): the shell publishes the ancestors of the
// current route and SharedPageHeader draws them under the page title, so there is one trail, not two. The page
// title arrives after hydration (the page registers it) and the shell names the current page only then, so both
// renders agree.
// The open application's identity (app-identity.css) rides on <html>, so overlays teleported to <body> (slide-overs, modals,
// popovers, menus, toasts) inherit it. An application's settings page takes that application's identity too.
const appScope = computed(() => appScopeFor(route.path, activeModule.value))
const documentTitle = computed(() => routeError.value
  ? undefined
  : shellDocumentTitle({
      path: route.path,
      pageTitle: pageTitle.value,
      activeModule: activeModule.value,
      rail: rail.value.all,
      brandingName: branding.value?.name,
      t,
    }))
useHead(() => ({ title: documentTitle.value, htmlAttrs: { 'data-app': appScope.value } }))
const trail = computed(() => shellBreadcrumb({ path: route.path, pageTitle: hydrated.value ? pageTitle.value : null, t, rail: rail.value.all, identity: identity?.value }))
providePageTrail(trail)
// The page header draws the tile and the one-line tagline before its title from the application that owns the
// route; a page no application owns (account, search) gets the generic icon. The tagline belongs to the
// application's landing page only (DESIGN.md §3); deeper pages of the application publish none.
providePageApp(() => {
  if (route.path === '/account' || route.path.startsWith('/account/')) return { icon: 'i-lucide-user-round', label: t('nav.account'), to: '/account' }
  const owner = rail.value.all.find(item => item.id === activeModule.value)
  if (!owner) return { icon: 'i-lucide-layout-grid' }
  const taglineKey = `launcher.apps.${owner.id}.description`
  return {
    icon: owner.icon,
    id: owner.id,
    tileAppId: appScope.value,
    label: t(owner.labelKey),
    to: owner.to,
    tagline: route.path === owner.to && te(taglineKey) ? t(taglineKey) : undefined,
    hideMobileRootTrail: activeModule.value === 'settings',
  }
})
// The deleted route sheet restored focus when it closed; an ordinary page has
// no such moment, so a keyboard or screen-reader user pressing Escape on a
// record used to land on the list with focus on <body>. Moving focus to the
// main region after each navigation replaces that. Pages are not dialogs, so
// this is a focus move, not a trap, and the first load is left alone.
const shellMain = ref<HTMLElement | null>(null)
// route.path, not fullPath: a same-page filter or tab change must not yank
// focus out of the control the user is currently operating.
// A route change replays the page entrance (`.liwan-page-enter`, a fade with a short rise) on <main>. It is a CSS animation, not a
// Vue <Transition>, because a page whose root is a fragment (a list plus its create panel) cannot be animated by one.
function replayPageEnter() {
  const element = shellMain.value
  if (!element) return
  element.classList.remove('liwan-page-enter')
  void element.offsetWidth
  element.classList.add('liwan-page-enter')
}
watch(
  () => [route.path, route.meta.pageEntranceGroup?.(route.path)] as const,
  ([path, group], [previousPath, previousGroup]) => {
    if (path === previousPath) return
    if (!group || group !== previousGroup) replayPageEnter()
    if (!import.meta.client) return
    // preventScroll leaves Nuxt's own scroll restoration in charge.
    nextTick(() => shellMain.value?.focus({ preventScroll: true }))
  },
)
</script>

<template>
  <ShellFrame :dock-open="assistant.shown.value" :full-canvas="route.path === '/ai'">
    <template #sidebar><AppSidebar v-model:drawer-open="drawerOpen" /></template>
    <template #topbar><AppTopBar /></template>
    <main ref="shellMain" tabindex="-1" data-testid="shell-main" class="liwan-shell-main focus:outline-none" :style="notice?.key === 'demo_active' ? { paddingInlineEnd: 'calc(var(--liwan-pad-x) + var(--liwan-control-h-xl))' } : undefined">
      <ShellNoticeBar v-if="notice" :notice="notice" :summary-open="setupWizardOpen" @dismiss="dismiss(notice)" @reopen="openWizard({ view: 'welcome' })" />
      <SettingsMobileNav v-if="activeModule === 'settings'" :identity="identity" class="mb-4 md:hidden" />
      <slot />
    </main>
    <template #dock><SlideOverHost mode="dock" /></template>
    <template #bottom><AppTabBar v-model:open="drawerOpen" /></template>
    <template #overlay>
      <SlideOverHost mode="overlay" />
      <AppDrawer v-model:open="drawerOpen" />
      <SetupWizardModal :demo-notice="notice" />
    </template>
  </ShellFrame>
</template>

<script setup lang="ts">
import { useMediaQuery } from '@vueuse/core'
import type { ShellFooterTool, ShellNavigationLink } from '@liwan/ui/app/types/shell'
import { useSwitchCompany } from '@/composables/useSwitchCompany'
import { companySwitching } from '@/utils/companySwitch'
import { useApplicationNavigation } from '@/composables/useApplicationNavigation'
import { assistantSidebarView, useAssistantSheet } from '@/composables/useAssistantSheet'
import { useCoreApps } from '@/composables/useCoreApps'
import { useShellModel } from '@/composables/useShellModel'
import SettingsSearch from '@/components/settings/SettingsSearch.vue'
import { canReachPath } from '@/utils/accessPolicy'

// The one sidebar. Under the brand, in both modes, the organisation card and the icon row of the core applications
// (يومي، أعمالي، المحادثات), each opening its own page. Global mode (the day page, the start pages, search,
// notifications) then lists the base applications (documents, operations) in their own section and the pinned
// applications under «تطبيقاتي». App mode (an application, settings or the self-service pages): the application
// switcher mirrors those groups above the application's links. The footer holds settings and help, plus the
// applications catalogue in the fixed sidebar; the account is in the top bar. `surface="drawer"` is the same
// content inside the phone or tablet drawer, without the brand and the core row.
const props = withDefaults(defineProps<{ surface?: 'sidebar' | 'drawer' }>(), { surface: 'sidebar' })
const emit = defineEmits<{ navigate: [] }>()
const { t } = useI18n()
const drawerOpen = defineModel<boolean>('drawerOpen', { default: false })
const route = useRoute()
const hydrated = useHydrated()
const { branding } = useBranding()
const { me } = useMe()
const toast = useToast()
const switchCompany = useSwitchCompany()
async function switchTo(companyId: number) {
  try {
    await switchCompany(companyId)
  } catch (cause) {
    toast.add({ title: cause instanceof Error ? cause.message : t('errors.generic'), color: 'error' })
  }
}
const shell = useShellModel()
const navigation = useApplicationNavigation()
const coreItems = useCoreApps()
const assistant = useAssistantSheet()
const isDesktop = useMediaQuery('(min-width: 1100px)', { ssrWidth: 1280 })
const aiSidebar = computed(() => (props.surface === 'sidebar' && isDesktop.value && assistant.onSurfacePage.value && assistant.surface.value?.loadSidebar ? assistantSidebarView(assistant.surface.value) : null))

const prefix = computed(() => props.surface === 'drawer' ? 'mobile-' : '')
// A person who can work in several companies of the tenant always sees which one the next save goes to: the card
// names the working company then. With one company it names the tenant (its branding), as before.
const companies = computed(() => me.value?.companies ?? [])
const tenantName = computed(() => companies.value.length > 1
  ? me.value!.company.name
  : branding.value?.name?.trim() || me.value?.company.name || '')
const initial = (text: string) => Array.from(text.trim())[0]?.toLocaleUpperCase() ?? '?'
const onAppsPage = computed(() => route.path === '/apps' || route.path.startsWith('/apps/'))

const link = (id: string, label: string, icon: string, to: string, active: boolean, app?: string): ShellNavigationLink =>
  ({ id, label, icon, to, active, app, testId: `navigation-app-${id}` })
const pinnedRows = computed<ShellNavigationLink[]>(() => shell.pinned.value.map(item => link(item.id, t(item.labelKey), item.icon, item.to, shell.activeModule.value === item.id, item.id)))
// The injected rail may retain an earlier profile: the footer checks its destination against this live identity too.
const settings = computed(() => shell.rail.value.utility.find(item => item.id === 'settings' && canReachPath(me.value, item.to)))
// The base applications (documents, operations): the section above «تطبيقاتي», and in app mode the switcher's rows.
const baseRows = computed<ShellNavigationLink[]>(() =>
  shell.rail.value.base.map(item => link(item.id, t(item.labelKey), item.icon, item.to, shell.activeModule.value === item.id, item.id)),
)
// In the drawer the app grid or the pinned list already provides application navigation.

const footerTools = computed<ShellFooterTool[]>(() => [
  ...(props.surface === 'sidebar' ? [{ id: 'apps', label: t('nav.allAppsCaption'), tip: t('nav.allApps'), icon: 'i-lucide-layout-grid', to: '/apps', active: onAppsPage.value }] : []),
  ...(settings.value ? [{ id: settings.value.id, label: t(settings.value.labelKey), icon: settings.value.icon, to: settings.value.to, active: navigation.activeId.value === settings.value.id }] : []),
  { id: 'help', label: t('nav.helpCaption'), tip: t('help.title'), icon: 'i-lucide-circle-help', to: '/help', active: route.path === '/help' },
])
const app = computed(() => navigation.item.value)
const switchItems = computed(() => {
  // An unpinned application opened by direct link still needs a current row, without changing the saved pins.
  const current = shell.rail.value.applications.find(item => item.id === app.value?.id)
  const mine = current && !pinnedRows.value.some(row => row.id === current.id)
    ? [...pinnedRows.value, link(current.id, t(current.labelKey), current.icon, current.to, true, current.id)]
    : pinnedRows.value
  return [
    { label: t('nav.baseApps'), items: baseRows.value },
    { label: t('nav.myApps'), items: mine },
  ].filter(group => group.items.length)
})
</script>

<template>
  <component :is="aiSidebar" v-if="aiSidebar" />
  <ShellSidebar
    v-else
    :label="t('nav.sidebar')"
    :brand-name="t('nav.platformName')"
    :caption="t('nav.platformCaption')"
    :home-to="shell.homePath.value"
    :surface="props.surface"
    :mode="navigation.mode.value"
    :test-id-prefix="prefix"
  >
    <template #org>
      <ShellTip v-if="props.surface === 'sidebar'" :label="t('nav.navigation')">
        <button type="button" class="liwan-rail-menu" data-testid="rail-navigation-trigger" :disabled="!hydrated" :aria-label="t('nav.navigation')"
          aria-haspopup="dialog" :aria-expanded="drawerOpen" :aria-controls="drawerOpen ? 'mobile-navigation' : undefined" @click="drawerOpen = true">
          <UIcon name="i-lucide-panel-right-open" class="size-5 ltr:rotate-180" aria-hidden="true" />
        </button>
      </ShellTip>
      <ShellOrgCard
        v-if="tenantName" :name="tenantName" :initial="initial(tenantName)" :logo-url="branding?.logo_url"
        :companies="companies" :current-id="me?.company.id" :menu-label="t('nav.switchCompany')"
        :disabled="!hydrated || companySwitching" :test-id-prefix="prefix" @select="switchTo"
      />
    </template>

    <template #core>
      <ShellCoreApps :label="t('nav.coreApps')" :items="coreItems" :test-id-prefix="prefix" @navigate="emit('navigate')" />
    </template>

    <template v-if="navigation.mode.value === 'global'">
      <ShellNavSection v-if="baseRows.length" :label="t('nav.baseApps')" :title="t('nav.baseApps')" :items="baseRows" :test-id-prefix="prefix" :hydrated="hydrated" @navigate="emit('navigate')" />
      <ShellNavSection :label="t('nav.myApps')" :title="t('nav.myApps')" :action="{ label: t('app.edit'), to: '/apps' }" :items="pinnedRows" :test-id-prefix="prefix" :hydrated="hydrated" @navigate="emit('navigate')" />
    </template>
    <template v-else-if="app">
      <ShellAppSwitcher :app="app" :groups="switchItems" :menu-label="t('nav.switchApp')" :disabled="!hydrated" :test-id-prefix="prefix"
        :drawer="props.surface === 'drawer' ? { all: t('nav.allAppsCount', { count: switchItems.reduce((sum, group) => sum + group.items.length, 0) }), collapse: t('nav.collapseApps'), sections: t('nav.appSections') } : undefined"
        @navigate="emit('navigate')" />
      <SettingsSearch v-if="app.id === 'settings'" :identity="me" class="px-2 pb-2" @navigate="emit('navigate')" />
      <ShellNavSection v-for="section in app.sections" :key="section.id" :label="app.label" :title="section.title || undefined" :items="section.items" :test-id-prefix="prefix" :hydrated="hydrated" @navigate="emit('navigate')" />
    </template>

    <template #footer>
      <ShellFooterBar :label="t('nav.footerShortcuts')" :tools="footerTools" :test-id-prefix="prefix" @navigate="emit('navigate')" />
    </template>
  </ShellSidebar>
</template>

<script setup lang="ts">
import AssistantButton from '@/components/shell/AssistantButton.vue'
import GlobalSearch from '@/components/shell/GlobalSearch.vue'
import AppUserMenu from '@/components/shell/AppUserMenu.vue'
import NotificationCenter from '@/components/notifications/NotificationCenter.vue'
import SetupHeaderBar from '@/components/setup/SetupHeaderBar.vue'
import { goKeyTargets } from '@/composables/nav/paletteModel'
import { useNav, type ShellContextLink } from '@/composables/nav/shellModules'
import { pinnedCreateLinks } from '@/composables/nav/sidebarModel'
import { clickPageCreate, createShortcutTarget, focusListSearch } from '@/composables/shortcuts/targets'
import { useShellModel } from '@/composables/useShellModel'
import { useShellShortcuts } from '@/composables/useShellShortcuts'

// The flat 68px top bar, start to end: the ⌘K command palette, the setup completion pill (while setup is open),
// the assistant, the notifications, and the user menu at the far end. It also hosts the shell's one keyboard listener
// (useShellShortcuts). On a phone the bar shows the product mark beside the search icon.
// Application tool panels left this bar (DESIGN.md §3, 2026-11-21); the sidebar core row and phone tab bar carry them.
const { t } = useI18n()
const route = useRoute()
const { can } = useAccess()
const { me } = useMe()
const shell = useShellModel()
const locationLabel = computed(() => {
  if (route.path === '/') return t('nav.home')
  if (route.path === '/apps') return t('nav.allApps')
  if (route.path === '/help') return t('help.title')
  if (route.path === '/account' || route.path.startsWith('/account/')) return t('nav.account')
  const current = shell.rail.value.all.find(item => item.id === shell.activeModule.value)
  return current ? t(current.labelKey) : ''
})

useShellShortcuts({
  'focus-search': () => focusListSearch(document),
  create: () => {
    if (clickPageCreate(document)) return true
    // Manifest create targets remain available independently of sidebar navigation.
    const createLinks = pinnedCreateLinks(shell.contextLinks.value, route.path)
    const target = createShortcutTarget(createLinks, link => shell.createTo(link as ShellContextLink), route.path)
    if (!target) return false
    void navigateTo(target)
    return true
  },
  go: ({ key }) => {
    const target = goKeyTargets(useNav(me.value)).get(key)
    if (target) void navigateTo(target.to)
    return true
  },
})
</script>

<template>
  <ShellTopBar :label="t('nav.header')">
    <template #start>
      <NuxtLink :to="shell.homePath.value" class="liwan-shell-mark" :aria-label="`${t('nav.platformName')}: ${t('nav.home')}`">
        <SharedBrandWordmark size="md" mark-only />
        <span data-slot="label" class="hidden md:inline">{{ t('nav.platformName') }}</span>
      </NuxtLink>
      <span v-if="locationLabel" class="liwan-shell-location truncate font-semibold">{{ locationLabel }}</span>
    </template>
    <template #search><GlobalSearch /></template>
    <template #end><SetupHeaderBar />
      <AssistantButton />
      <ShellCallChip />
      <div v-if="can('liwan.notifications')" class="liwan-tools" role="group" :aria-label="t('nav.tools')">
        <NotificationCenter />
      </div>
      <AppUserMenu />
    </template>
  </ShellTopBar>
</template>

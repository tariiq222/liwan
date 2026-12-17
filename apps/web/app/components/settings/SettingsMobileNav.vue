<script setup lang="ts">
import type { DropdownMenuItem } from '@nuxt/ui'
import type { AccessIdentity } from '@/utils/accessPolicy'
import { normalizedPath } from '@/utils/routePath'
import { settingsPageForPath, settingsPartTarget } from '@/composables/nav/settingsSections'
import { visibleSettingsPages } from '@/composables/nav/shellModules'

// Compact single-row mobile settings switcher: one grouped page selector (core platform settings, then per-application
// settings) paired on the same 44px row with an in-page sections menu whenever the open page has two or more anchors.
const props = defineProps<{ identity?: AccessIdentity }>()

const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const activePart = useSettingsActivePart()

const pages = computed(() => visibleSettingsPages(props.identity))
const currentPage = computed(() => settingsPageForPath(route.path))
const currentEntry = computed(() => (currentPage.value ? pages.value.find(entry => entry.page.id === currentPage.value!.id) : undefined))

const currentPageLabel = computed(() => currentEntry.value ? t(currentEntry.value.page.labelKey) : t('nav.settings'))
const currentPageIcon = computed(() => currentEntry.value?.page.icon ?? 'i-lucide-settings')

const anchorParts = computed(() => {
  const entry = currentEntry.value
  if (!entry || entry.page.groups?.length) return []
  if (normalizedPath(route.path) !== normalizedPath(entry.page.to)) return []
  const parts = entry.parts.filter(part => !part.to)
  return parts.length >= 2 ? parts : []
})

const activeAnchorId = computed(() => {
  const ids = anchorParts.value.map(part => part.id)
  if (!ids.length) return null
  const hashId = hydrated.value ? route.hash.replace(/^#/, '') : ''
  return [activePart.value, hashId].find(id => id && ids.includes(id)) ?? ids[0] ?? null
})

const activeAnchor = computed(() => anchorParts.value.find(part => part.id === activeAnchorId.value) ?? anchorParts.value[0] ?? null)
const activeAnchorLabel = computed(() => activeAnchor.value ? t(activeAnchor.value.labelKey) : t('app.sectionsNav'))

type SettingsPageEntry = ReturnType<typeof visibleSettingsPages>[number]

function toPageMenuItem(entry: SettingsPageEntry): DropdownMenuItem {
  const isActive = currentPage.value?.id === entry.page.id
  return {
    label: t(entry.page.labelKey),
    icon: entry.page.icon,
    to: entry.parts[0]?.to ?? entry.page.to,
    active: isActive,
    ...(isActive ? { 'aria-current': 'page' as const } : {}),
    'data-testid': `settings-mobile-nav-${entry.page.id}`,
  }
}

const pageMenuItems = computed<DropdownMenuItem[][]>(() => {
  const core = pages.value.filter(entry => !entry.page.group).map(toPageMenuItem)
  const apps = pages.value.filter(entry => Boolean(entry.page.group)).map(toPageMenuItem)
  const groups: DropdownMenuItem[][] = []
  if (core.length) groups.push(core)
  if (apps.length) groups.push([{ type: 'label', label: t('settings.sections.apps.title') }, ...apps])
  return groups
})

function scrollToAnchor(partId: string) {
  if (typeof document === 'undefined' || typeof window === 'undefined') return
  const target = document.getElementById(partId)
  if (!target) return
  activePart.value = partId
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  requestAnimationFrame(() => {
    target.scrollIntoView({ block: 'start', behavior: reduced ? 'auto' : 'smooth' })
  })
  history.replaceState(history.state, '', `${location.pathname}${location.search}#${partId}`)
}

const anchorMenuItems = computed<DropdownMenuItem[][]>(() => {
  const entry = currentEntry.value
  if (!entry || !anchorParts.value.length) return []
  return [
    anchorParts.value.map((part): DropdownMenuItem => {
      const isActive = activeAnchorId.value === part.id
      return {
        label: t(part.labelKey),
        icon: part.icon,
        to: settingsPartTarget(entry.page, part),
        active: isActive,
        ...(isActive ? { 'aria-current': 'location' as const } : {}),
        'data-testid': `settings-mobile-anchor-${part.id}`,
        onSelect: () => scrollToAnchor(part.id),
      }
    }),
  ]
})
</script>

<template>
  <nav
    v-if="pages.length"
    :aria-label="t('nav.settings')"
    data-testid="settings-mobile-nav"
    class="flex min-w-0 max-w-full items-center gap-2"
  >
    <div class="min-w-0 flex-1">
      <UDropdownMenu
        :items="pageMenuItems"
        :modal="false"
        :disabled="!hydrated"
        :content="{ align: 'start', sideOffset: 6 }"
        :ui="{
          content: 'min-w-60 w-(--reka-dropdown-menu-trigger-width)',
          item: 'min-h-[44px] items-center gap-2.5',
          label: 'px-2 py-1.5 text-xs font-semibold text-muted',
        }"
      >
        <UButton
          type="button"
          color="neutral"
          variant="outline"
          :icon="currentPageIcon"
          :label="currentPageLabel"
          trailing-icon="i-lucide-chevron-down"
          :disabled="!hydrated"
          :aria-label="`${t('nav.settings')}: ${currentPageLabel}`"
          data-testid="settings-mobile-page-trigger"
          class="min-h-[44px] w-full justify-between px-3.5"
          :ui="{ label: 'min-w-0 flex-1 truncate text-start', trailingIcon: 'shrink-0 text-muted' }"
        />
        <template #item-trailing="{ active }">
          <UIcon v-if="active" name="i-lucide-check" class="size-4 shrink-0 text-highlighted" aria-hidden="true" />
        </template>
      </UDropdownMenu>
    </div>
    <UDropdownMenu
      v-if="anchorParts.length && currentEntry"
      :items="anchorMenuItems"
      :modal="false"
      :disabled="!hydrated"
      :content="{ align: 'end', sideOffset: 6 }"
      :ui="{
        content: 'min-w-52',
        item: 'min-h-[44px] items-center gap-2.5',
      }"
    >
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        icon="i-lucide-list"
        :label="activeAnchorLabel"
        trailing-icon="i-lucide-chevron-down"
        :disabled="!hydrated"
        :aria-label="`${t('app.sectionsNav')}: ${activeAnchorLabel}`"
        data-testid="settings-mobile-anchors"
        class="min-h-[44px] min-w-0 shrink-0 max-w-[48%] justify-between px-3"
        :ui="{ label: 'min-w-0 flex-1 truncate text-start', trailingIcon: 'shrink-0 text-muted' }"
      />
      <template #item-trailing="{ active }">
        <UIcon v-if="active" name="i-lucide-check" class="size-4 shrink-0 text-highlighted" aria-hidden="true" />
      </template>
    </UDropdownMenu>
  </nav>
</template>

<script setup lang="ts">
import type { AccessIdentity } from '@/utils/accessPolicy'
import { normalizedPath } from '@/utils/routePath'
import { settingsPageForPath, settingsPartTarget } from '@/composables/nav/settingsSections'
import { visibleSettingsPages } from '@/composables/nav/shellModules'

// Compact mobile settings switcher: a horizontally scrollable row of visible core and application settings pages,
// plus a second row of in-page anchor chips whenever the open page has non-tabbed sections.
const props = defineProps<{ identity?: AccessIdentity }>()

const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const activePart = useSettingsActivePart()
const sectionStrip = ref<HTMLElement | null>(null)

const pages = computed(() => visibleSettingsPages(props.identity))
const currentPage = computed(() => settingsPageForPath(route.path))
const currentEntry = computed(() => (currentPage.value ? pages.value.find(entry => entry.page.id === currentPage.value!.id) : undefined))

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

function revealActiveSection(smooth: boolean) {
  if (typeof window === 'undefined') return
  const strip = sectionStrip.value
  const active = strip?.querySelector<HTMLElement>('[aria-current="page"]')
  if (!strip || !active || strip.scrollWidth <= strip.clientWidth + 1) return
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  active.scrollIntoView({ inline: 'nearest', block: 'nearest', behavior: smooth && !reduced ? 'smooth' : 'auto' })
}

function onAnchorClick(event: MouseEvent, partId: string) {
  if (typeof document === 'undefined' || typeof window === 'undefined') return
  if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return
  const target = document.getElementById(partId)
  if (!target) return
  event.preventDefault()
  activePart.value = partId
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  target.scrollIntoView({ block: 'start', behavior: reduced ? 'auto' : 'smooth' })
  history.replaceState(history.state, '', `${location.pathname}${location.search}#${partId}`)
}

onMounted(() => revealActiveSection(false))
watch(() => currentPage.value?.id, () => nextTick(() => revealActiveSection(true)))
</script>

<template>
  <div v-if="pages.length" data-testid="settings-mobile-nav" class="min-w-0 max-w-full space-y-2">
    <nav
      ref="sectionStrip"
      :aria-label="t('nav.settings')"
      class="liwan-thin-scroll flex min-w-0 max-w-full items-center gap-2 overflow-x-auto px-0.5 py-0.5"
    >
      <NuxtLink
        v-for="{ page, parts } in pages"
        :key="page.id"
        :to="parts[0]?.to ?? page.to"
        :aria-current="currentPage?.id === page.id ? 'page' : undefined"
        :data-active="currentPage?.id === page.id ? 'true' : undefined"
        :data-testid="`settings-mobile-nav-${page.id}`"
        class="inline-flex min-h-11 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-control px-3.5 text-sm transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary motion-reduce:transition-none"
        :class="currentPage?.id === page.id ? 'bg-(--liwan-ink) font-semibold text-(--liwan-on-ink)' : 'bg-default font-medium text-toned ring ring-default hover:bg-muted hover:text-highlighted'"
      >
        <UIcon :name="page.icon" aria-hidden="true" class="size-4 shrink-0" />
        <span>{{ t(page.labelKey) }}</span>
      </NuxtLink>
    </nav>
    <nav
      v-if="anchorParts.length && currentEntry"
      :aria-label="t('app.sectionsNav')"
      data-testid="settings-mobile-anchors"
      class="liwan-thin-scroll flex min-w-0 max-w-full items-center gap-1.5 overflow-x-auto px-0.5 py-0.5"
    >
      <NuxtLink
        v-for="part in anchorParts"
        :key="part.id"
        :to="settingsPartTarget(currentEntry.page, part)"
        :aria-current="activeAnchorId === part.id ? 'location' : undefined"
        :data-active="activeAnchorId === part.id ? 'true' : undefined"
        :data-testid="`settings-mobile-anchor-${part.id}`"
        class="inline-flex min-h-9 shrink-0 items-center whitespace-nowrap rounded-inner px-2.5 text-xs transition-colors focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary motion-reduce:transition-none"
        :class="activeAnchorId === part.id ? 'bg-elevated font-semibold text-highlighted ring ring-default' : 'font-medium text-toned hover:bg-muted hover:text-highlighted'"
        @click="onAnchorClick($event, part.id)"
      >
        {{ t(part.labelKey) }}
      </NuxtLink>
    </nav>
  </div>
</template>

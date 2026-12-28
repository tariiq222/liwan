<script setup lang="ts">
import { refDebounced, useEventListener, useMediaQuery, useResizeObserver } from '@vueuse/core'
import type { CommandPaletteGroup, CommandPaletteItem, CommandPaletteProps } from '@nuxt/ui'
import { useNav } from '@/composables/nav/shellModules'
import { useShellModel } from '@/composables/useShellModel'
import { useApplicationNavigation } from '@/composables/useApplicationNavigation'
import {
  commandItems, markCurrentPaletteGroups, paletteNavigation, helpItems, paletteGroups, PALETTE_RESULT_LIMIT, visibleCommands, type PaletteItem,
} from '@/composables/nav/paletteModel'
import { effectiveActivePart, liveHash } from '@/composables/nav/settingsScroll'
import { useSettingsActivePart } from '@/composables/useSettingsScrollSpy'
import { isApplePlatform } from '@liwan/ui/app/composables/shortcuts/keymap'
import { useAppSearch } from '@/composables/useAppSearch'
import { filterPaletteItems } from '@/composables/nav/paletteSearch'
import { paletteNavigationBlocked, shouldRestoreTriggerFocus, usePalette } from '@/composables/usePalette'
import { clearNavigationFocus, offerNavigationFocus } from '@liwan/ui/app/composables/useNavigationFocus'

// The command palette (Tasmim spec §5) and still the one approved search overlay
// (DESIGN.md §5; tools/ui_policy.py OVERLAY_OWNERS): Go to (the nav the user can reach),
// Search (one group per manifest provider), Actions (manifest commands), and the `?`
// shortcut help as a second view of the same dialog. Keys are bound in useShellShortcuts.
const { t, localeProperties } = useI18n()
const appConfig = useAppConfig()
const { identity: me, rail, pinned, contextLinks } = useShellModel()
const { item: application } = useApplicationNavigation()
const activePart = useSettingsActivePart()
const { can } = useAccess()
const { $api } = useApi()
const route = useRoute()
const hydrated = useHydrated()
const reduceMotion = useMediaQuery('(prefers-reduced-motion: reduce)')
const { open, view, term, close, reset } = usePalette()
const trimmed = computed(() => term.value.trim())
const debounced = refDebounced(trimmed, 200)
const sections = useAppSearch({ term: trimmed, debounced, gate: () => open.value && view.value === 'main', requireTerm: true, can, api: $api })
// ⌘ on Apple platforms, Ctrl elsewhere; SSR and the first client render agree on ⌘.
const metaKey = ref('⌘')
onMounted(() => { if (!isApplePlatform(navigator)) metaKey.value = 'Ctrl ' })
watch(() => route.fullPath, () => { if (open.value) close() })

const sectionFor = (id: string) => sections.find(section => section.provider.id === id)
const searching = computed(() => !!trimmed.value && sections.some(section => section.visible.value && section.waiting.value))

// A link selection that leaves the page hands focus to the layout, which focuses <main>
// after the route changes; otherwise reka returns focus to the trigger or to the element
// that had it when ⌘K was pressed. The destination is compared with the page the palette was
// opened on, not with the route at close time: the navigation has usually finished by then, and
// restoring focus would then pull it back from <main> to the trigger.
// When a guard blocks that navigation (an unsaved draft), the page does not change: the trigger
// is handed to the draft guard for after its dialog, and focus goes back to it (Tasmim Plan 4).
let leavingFor: string | null = null
let leavingFrom = ''
let navigatingFromPalette = false
let closedWithoutRestore = false
const router = useRouter()
const triggerElement = () => document.querySelector<HTMLElement>('[data-testid="global-search-trigger"]')
function pathOf(to: PaletteItem['to']): string | null {
  if (typeof to === 'string') return to.split(/[?#]/, 1)[0] ?? to
  return to && typeof to === 'object' && 'path' in to && typeof to.path === 'string' ? to.path : null
}
function onCloseAutoFocus(event: Event) {
  closedWithoutRestore = !shouldRestoreTriggerFocus(leavingFor, leavingFrom)
  if (closedWithoutRestore) event.preventDefault()
  leavingFor = null
}
const stopAfterEach = router.afterEach((_to, _from, failure) => {
  const fromPalette = navigatingFromPalette
  navigatingFromPalette = false
  clearNavigationFocus()
  if (!fromPalette || !paletteNavigationBlocked(failure)) return
  // Still closing: reka restores the trigger. Already closed: restore it, unless a dialog (the draft guard) holds focus.
  leavingFor = null
  if (closedWithoutRestore && document.activeElement === document.body) triggerElement()?.focus({ preventScroll: true })
})
onBeforeUnmount(stopAfterEach)
// A selection that never produced a navigation must not leave the hand-off armed for an
// unrelated, later draft guard: each new opening starts clean.
watch(open, isOpen => {
  if (!isOpen) return
  navigatingFromPalette = false
  clearNavigationFocus()
})
const currentLocation = computed(() => {
  const hash = open.value && hydrated.value ? liveHash(route.hash, typeof window !== 'undefined' ? window.location.hash : undefined) : ''
  return {
    path: route.path,
    query: route.query,
    hash,
    activePart: effectiveActivePart(route.path, contextLinks.value, activePart.value, hash),
  }
})
function toItem(item: PaletteItem): CommandPaletteItem {
  const { action, ...rest } = item
  return {
    ...rest,
    // The only filled row is the keyboard-selected one: a link to the page the person is on must not read as selected
    // (UCommandPalette fills the router's active link), so it is flagged `current` and shown with a trailing marker.
    active: false,
    current: !!item.current,
    onSelect(event: Event) {
      if (!action) {
        leavingFor = pathOf(item.to)
        leavingFrom = route.path
        closedWithoutRestore = false
        if (leavingFor !== null) {
          navigatingFromPalette = true
          offerNavigationFocus(triggerElement)
        }
        close()
        return
      }
      event.preventDefault()
      if (action.kind === 'shortcuts') view.value = 'shortcuts'
      else if (action.kind === 'retry') sectionFor(action.section)?.refetch()
    },
  }
}
// The input forwards unknown attributes to the field; its prop type does not list aria-label.
const inputProps = computed(() => ({ id: 'global-search-input', 'aria-label': t('app.search'), autocomplete: 'off' }) as CommandPaletteProps['input'])
// Nuxt UI renders the results listbox without a name and its scroll viewport without a tab stop
// (axe: aria-input-field-name, scrollable-region-focusable) and exposes no prop for either, so
// both are set on the rendered nodes whenever the palette mounts or updates (vnode hooks below).
// Options stay reachable through the input.
function nameResults() {
  // The palette's root is a fragment, so its vnode has no element; the nodes are found by test id, after the DOM patch.
  void nextTick(patchResults)
}
function patchResults() {
  const root = document.querySelector('[data-testid="command-palette"]')
  root?.querySelector('[role="listbox"]')?.setAttribute('aria-label', view.value === 'shortcuts' ? t('shortcuts.title') : t('app.search'))
  // A focusable viewport is no longer presentational, so it becomes a plain group (a listbox may own groups).
  const viewport = root?.querySelector<HTMLElement>('[data-slot="viewport"]')
  viewport?.setAttribute('tabindex', '0')
  viewport?.setAttribute('role', 'group')
  resultsViewport.value = viewport
  updateScrollCue()
}
// Keep native scrolling and its draggable thumb. On systems with auto-hiding overlay scrollbars,
// also paint the scroll position on the listbox so it remains visible at rest.
const MORE_BELOW_SLACK = 4
const resultsViewport = shallowRef<HTMLElement | null>()
function updateScrollCue() {
  const viewport = resultsViewport.value
  if (!viewport) return
  const { clientHeight, scrollHeight, scrollTop, parentElement } = viewport
  if (scrollHeight - scrollTop - clientHeight > MORE_BELOW_SLACK) viewport.dataset.more = 'true'
  else delete viewport.dataset.more
  if (!parentElement) return
  if (scrollHeight > clientHeight && viewport.offsetWidth === viewport.clientWidth) {
    parentElement.style.setProperty('--thumb-size', `${100 * clientHeight / scrollHeight}%`)
    parentElement.style.setProperty('--thumb-start', `${100 * scrollTop / scrollHeight}%`)
  } else {
    parentElement.style.removeProperty('--thumb-size')
    parentElement.style.removeProperty('--thumb-start')
  }
}
useEventListener(resultsViewport, 'scroll', updateScrollCue, { passive: true })
useResizeObserver(resultsViewport, updateScrollCue)
function onBackspace() {
  if (view.value === 'shortcuts' && !term.value) view.value = 'main'
}

// UCommandPalette slices every group at `fuse.resultLimit`, including the ones it does not search (Apps, Go to,
// Actions, the shortcut table). A fixed number cannot know how many destinations a tenant's applications add, so the cut
// is the largest group's own size: it never removes a row, and the search sections still cap themselves at
// PALETTE_SECTION_LIMIT with their own «عرض المزيد».
// Read from `liveGroups` (what the palette is about to draw), not the rendered copy: `groups` is cleared during the exit
// animation, and a cut of 0 would blank the list mid-close.
const paletteLimit = computed(() => Math.max(
  PALETTE_RESULT_LIMIT,
  ...liveGroups.value.map(group => group.items?.length ?? 0),
))

/** Keep UCommandPalette's per-group slice above the largest group size; client-side filtering uses
 *  `postFilter` with `filterPaletteItems` so the visible input stays untouched (no live character rewriting)
 *  while Arabic variants and Latin case still fold identically on both sides. */
const paletteFuse = computed(() => ({
  resultLimit: paletteLimit.value,
}))

// Rows are at least one control height (--liwan-control-h, 36px at the shell's 0.9 scale) with `--text-sm` text. The
// keyboard-selected row gets the accented surface in the dark theme, where the library's elevated/50 fill is nearly the
// dialog's own colour. The chord hint is one column at the row's inline-end edge (see the trailing slot).
const paletteUi = {
  item: 'min-h-(--liwan-control-h) items-center gap-2.5 px-2 py-1.5 text-sm dark:data-highlighted:not-data-disabled:before:bg-accented',
}

const liveGroups = computed<CommandPaletteGroup<CommandPaletteItem>[]>(() => {
  if (!open.value) return []
  const visible = useNav(me.value)
  const shortcutsEntry: PaletteItem = { id: 'command:shortcuts', label: t('shortcuts.title'), icon: 'i-lucide-keyboard', kbds: ['?'], kbdsHidden: true, action: { kind: 'shortcuts' } }
  return markCurrentPaletteGroups(paletteGroups({
    view: view.value,
    term: trimmed.value,
    navigation: paletteNavigation(rail.value, pinned.value, visible, key => t(key), !!trimmed.value),
    application: application.value,
    search: sections.filter(section => section.visible.value).map(section => ({
      id: section.provider.id,
      label: t(section.provider.labelKey),
      icon: section.provider.icon,
      rows: section.rows.value,
      waiting: section.waiting.value,
      error: !!section.error.value,
      hasNext: section.hasNext.value,
      notice: section.truncated.value && section.provider.truncatedKey ? t(section.provider.truncatedKey) : null,
    })),
    actions: [...commandItems(visibleCommands(me.value), key => t(key), route.fullPath), shortcutsEntry],
    help: helpItems(visible, key => t(key), item => t('shortcuts.goTo', { name: t(item.labelKey) })),
    returnTo: route.fullPath,
    labels: {
      actions: t('search.actions'), shortcuts: t('shortcuts.title'),
      loading: t('search.loading'), error: t('search.error'), loadMore: t('app.loadMore'),
    },
  }), currentLocation.value, application.value).map((group): CommandPaletteGroup<CommandPaletteItem> => ({
    ...group,
    items: group.items.map(toItem),
    ignoreFilter: true,
    ...(group.ignoreFilter ? {} : { postFilter: (searchTerm: string, items: CommandPaletteItem[]) => filterPaletteItems(searchTerm, items) }),
  }))
})
// Closing keeps the last rows (and, in usePalette, the typed term) on screen while the exit animation
// runs; without it the empty state and an emptied input flash. `after:leave` clears them.
const groups = shallowRef<CommandPaletteGroup<CommandPaletteItem>[]>([])
watch(liveGroups, value => { if (open.value) groups.value = value }, { flush: 'sync', immediate: true })
function onAfterLeave() {
  if (open.value) return
  resultsViewport.value = null
  groups.value = []
  reset()
}
</script>

<template>
  <UModal
    v-model:open="open"
    :transition="!reduceMotion"
    :title="t('app.search')"
    :description="t('search.description')"
    :content="{ onCloseAutoFocus }"
    @after:leave="onAfterLeave"
    :ui="{ content: 'liwan-search-dialog max-w-2xl max-h-[min(620px,calc(100dvh-2rem))] gap-0 divide-y-0 overflow-hidden rounded-card p-0', overlay: 'liwan-search-overlay' }"
  >
    <UButton
      aria-keyshortcuts="Meta+K Control+K"
      color="neutral"
      variant="outline"
      class="liwan-search-trigger"
      data-testid="global-search-trigger"
      :disabled="!hydrated"
    >
      <span class="flex min-w-0 items-center gap-2">
        <UIcon name="i-lucide-search" class="size-4 shrink-0" aria-hidden="true" />
        <span data-slot="label" class="liwan-search-trigger-label truncate">{{ t('nav.searchLiwan') }}</span>
      </span>
      <UKbd dir="ltr" aria-hidden="true">{{ metaKey }}K</UKbd>
    </UButton>
    <template #content>
      <UCommandPalette
        v-model:search-term="term"
        :groups="groups"
        :placeholder="view === 'shortcuts' ? t('shortcuts.filter') : t('search.description')"
        :input="inputProps"
        :loading="searching"
        :fuse="paletteFuse"
        :ui="paletteUi"
        preserve-group-order
        :dir="localeProperties.dir"
        :data-view="view"
        data-testid="command-palette"
        class="max-h-[min(620px,calc(100dvh-2rem))]"
        @vue:mounted="nameResults"
        @vue:updated="nameResults"
        @keydown.backspace="onBackspace"
      >
        <template #close>
          <div class="flex shrink-0 items-center gap-1">
            <UButton
              v-if="view === 'shortcuts'"
              color="neutral"
              variant="ghost"
              square
              icon="i-lucide-arrow-left"
              :ui="{ leadingIcon: 'rtl:rotate-180' }"
              :aria-label="t('shortcuts.backToCommands')"
              data-testid="palette-back"
              @click="view = 'main'"
            />
            <UButton color="neutral" variant="ghost" square icon="i-lucide-x" :aria-label="t('search.close')" @click="close()" />
          </div>
        </template>
        <template #item-leading="{ item, ui }">
          <ShellAppTile v-if="item.app" :app="item.app" :icon="item.icon" />
          <UIcon v-else-if="item.loading" :name="appConfig.ui.icons.loading" data-slot="itemLeadingIcon" :class="ui.itemLeadingIcon({ loading: true })" aria-hidden="true" />
          <UIcon v-else-if="item.icon" :name="item.icon" data-slot="itemLeadingIcon" :class="ui.itemLeadingIcon()" aria-hidden="true" />
        </template>
        <template #item-trailing="{ item }">
          <span v-if="item.current" class="shrink-0 text-xs text-muted" data-testid="palette-current">{{ t('search.current') }}</span>
          <span v-if="item.kbds?.length" class="flex min-w-13 shrink-0 items-center justify-start gap-0.5" dir="ltr" :aria-hidden="item.kbdsHidden ? 'true' : undefined">
            <template v-for="kbd in item.kbds" :key="typeof kbd === 'string' ? kbd : kbd?.value">
              <UKbd v-if="typeof kbd === 'string'" :value="kbd" color="neutral" variant="soft" size="md" class="text-muted" />
            </template>
          </span>
        </template>
        <template #empty>
          <p class="px-4 py-10 text-center text-base text-muted">{{ t('app.noResults') }}</p>
        </template>
        <template #footer>
          <p v-if="view === 'shortcuts'" class="text-xs text-muted dark:text-toned" data-testid="palette-footer">{{ t('shortcuts.layoutNote') }}</p>
          <div v-else class="flex flex-wrap items-center gap-3 text-xs text-muted dark:text-toned" data-testid="palette-footer">
            <span class="flex items-center gap-1">
              <span class="flex gap-0.5" dir="ltr" aria-hidden="true"><UKbd value="arrowup" size="sm" /><UKbd value="arrowdown" size="sm" /></span>
              {{ t('search.footerMove') }}
            </span>
            <span class="flex items-center gap-1"><UKbd value="enter" size="sm" aria-hidden="true" />{{ t('search.footerOpen') }}</span>
            <span class="flex items-center gap-1"><UKbd value="escape" size="sm" aria-hidden="true" />{{ t('search.footerClose') }}</span>
          </div>
        </template>
      </UCommandPalette>
    </template>
  </UModal>
</template>

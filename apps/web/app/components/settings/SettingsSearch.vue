<script setup lang="ts">
import type { IconTint } from '@liwan/ui/app/types/shell'
import type { AccessIdentity } from '@/utils/accessPolicy'
import { foldForSearch } from '@/utils/searchFold'
import { settingsPartPath } from '@/composables/nav/settingsSections'
import { visibleSettingsDomains } from '@/composables/nav/shellModules'

interface SettingsSearchResult {
  id: string
  title: string
  subtitle: string
  to: string
  icon: string
  tint: IconTint
  keywords: string[]
}

const MAX_RESULTS = 15

const props = defineProps<{ identity?: AccessIdentity }>()
const emit = defineEmits<{ navigate: [] }>()
const query = defineModel<string>('query', { default: '' })

const { t } = useI18n()
const hydrated = useHydrated()
const listboxId = useId()
const rootEl = useTemplateRef<HTMLElement>('rootEl')
const open = ref(true)
const activeIndex = ref(0)

const trimmedQuery = computed(() => query.value.trim())

const catalog = computed<SettingsSearchResult[]>(() => {
  const items: SettingsSearchResult[] = []
  for (const visible of visibleSettingsDomains(props.identity)) {
    const domainLabel = t(visible.labelKey)
    const domainDescription = t(visible.domain.descriptionKey)
    const groupLabel = t(visible.domain.group === 'platform' ? 'settings.domains.groups.platform' : 'settings.domains.groups.apps')
    const seen = new Set<string>()
    const add = (item: SettingsSearchResult) => {
      const dedupeKey = `${item.title}\0${item.to}`
      if (seen.has(dedupeKey)) return
      seen.add(dedupeKey)
      items.push(item)
    }

    add({
      id: `domain-${visible.domain.id}`,
      title: domainLabel,
      subtitle: groupLabel,
      to: visible.to,
      icon: visible.domain.icon,
      tint: visible.domain.tint,
      keywords: [domainLabel, domainDescription, groupLabel],
    })

    for (const { page, parts } of visible.entries) {
      const pageLabel = t(page.labelKey)
      const pageTo = parts[0]?.to ?? page.to
      const tint = page.tint ?? visible.domain.tint

      if (visible.entries.length > 1) {
        add({
          id: `page-${page.id}`,
          title: pageLabel,
          subtitle: domainLabel,
          to: pageTo,
          icon: page.icon,
          tint,
          keywords: [pageLabel, domainLabel],
        })
      }

      for (const part of parts) {
        const partLabel = t(part.labelKey)
        const partTo = part.navTo ?? settingsPartPath(page, part)
        const subtitle = visible.entries.length > 1 && pageLabel !== domainLabel ? `${domainLabel} · ${pageLabel}` : domainLabel
        add({
          id: `part-${page.id}-${part.id}`,
          title: partLabel,
          subtitle,
          to: partTo,
          icon: part.icon,
          tint,
          keywords: [partLabel, pageLabel, domainLabel],
        })
      }
    }
  }
  return items
})

const results = computed<SettingsSearchResult[]>(() => {
  const needle = foldForSearch(trimmedQuery.value)
  if (!needle) return []
  const scored: Array<{ rank: number; item: SettingsSearchResult }> = []
  for (const item of catalog.value) {
    const foldedTitle = foldForSearch(item.title)
    if (foldedTitle.startsWith(needle)) {
      scored.push({ rank: 0, item })
    } else if (foldedTitle.includes(needle)) {
      scored.push({ rank: 1, item })
    } else if (item.keywords.some(text => foldForSearch(text).includes(needle))) {
      scored.push({ rank: 2, item })
    }
  }
  return scored
    .sort((a, b) => a.rank - b.rank)
    .slice(0, MAX_RESULTS)
    .map(entry => entry.item)
})

const panelOpen = computed(() => trimmedQuery.value.length > 0 && open.value)
const listboxOpen = computed(() => panelOpen.value && results.value.length > 0)
const activeOptionId = computed(() => (listboxOpen.value && results.value[activeIndex.value] ? `${listboxId}-option-${activeIndex.value}` : undefined))

watch(trimmedQuery, (value) => {
  activeIndex.value = 0
  if (value.length > 0) open.value = true
})

watch(results, (list) => {
  if (activeIndex.value >= list.length) activeIndex.value = 0
})

function clear() {
  query.value = ''
  open.value = false
  activeIndex.value = 0
}

function onResultClick() {
  clear()
  emit('navigate')
}

async function selectActive() {
  const selected = results.value[activeIndex.value]
  if (!selected) return
  clear()
  emit('navigate')
  await navigateTo(selected.to)
}

function onKeydown(event: KeyboardEvent) {
  if (!trimmedQuery.value) return
  if (event.key === 'Escape') {
    event.preventDefault()
    if (open.value) open.value = false
    else clear()
    return
  }
  if (!open.value || !results.value.length) return
  if (event.key === 'ArrowDown') {
    event.preventDefault()
    activeIndex.value = (activeIndex.value + 1) % results.value.length
  } else if (event.key === 'ArrowUp') {
    event.preventDefault()
    activeIndex.value = (activeIndex.value - 1 + results.value.length) % results.value.length
  } else if (event.key === 'Enter') {
    event.preventDefault()
    void selectActive()
  }
}

function onOutsidePointerDown(event: Event) {
  if (!open.value) return
  const target = event.target as Node | null
  if (rootEl.value && target && !rootEl.value.contains(target)) open.value = false
}

onMounted(() => {
  if (typeof document !== 'undefined') document.addEventListener('pointerdown', onOutsidePointerDown)
})

onBeforeUnmount(() => {
  if (typeof document !== 'undefined') document.removeEventListener('pointerdown', onOutsidePointerDown)
})
</script>

<template>
  <div ref="rootEl" class="relative" data-testid="settings-search">
    <UInput
      v-model="query"
      size="sm"
      icon="i-lucide-search"
      role="combobox"
      :placeholder="t('settings.search.placeholder')"
      :aria-label="t('settings.search.label')"
      :aria-expanded="listboxOpen ? 'true' : 'false'"
      aria-autocomplete="list"
      :aria-controls="listboxOpen ? listboxId : undefined"
      :aria-activedescendant="activeOptionId"
      :disabled="!hydrated"
      data-testid="settings-search-input"
      class="w-full"
      @focus="open = true"
      @keydown="onKeydown"
    >
      <template v-if="query" #trailing>
        <UButton
          type="button"
          color="neutral"
          variant="ghost"
          size="xs"
          icon="i-lucide-x"
          :aria-label="t('settings.search.clear')"
          :disabled="!hydrated"
          data-testid="settings-search-clear"
          @click="clear"
        />
      </template>
    </UInput>

    <div
      v-if="listboxOpen"
      :id="listboxId"
      role="listbox"
      :aria-label="t('settings.search.label')"
      data-testid="settings-search-results"
      class="absolute inset-x-0 top-full z-40 mt-1.5 max-h-80 overflow-y-auto rounded-control ring ring-default bg-default p-1.5 shadow-lg"
    >
      <NuxtLink
        v-for="(item, index) in results"
        :id="`${listboxId}-option-${index}`"
        :key="item.id"
        :to="item.to"
        role="option"
        :aria-selected="index === activeIndex ? 'true' : 'false'"
        :data-active="index === activeIndex ? 'true' : undefined"
        :data-testid="`settings-search-result-${item.id}`"
        class="flex min-h-[40px] items-center gap-2.5 rounded-control px-2 py-1.5 text-start transition-colors hover:bg-elevated data-[active=true]:bg-elevated"
        @mouseenter="activeIndex = index"
        @click="onResultClick"
      >
        <span class="liwan-icon-tile liwan-icon-tile--sm shrink-0" :data-tint="item.tint" aria-hidden="true">
          <UIcon :name="item.icon" class="size-4" />
        </span>
        <span class="min-w-0 flex-1">
          <span class="block truncate text-sm font-medium text-highlighted">{{ item.title }}</span>
          <span v-if="item.subtitle" class="block truncate text-xs text-muted">{{ item.subtitle }}</span>
        </span>
      </NuxtLink>
    </div>

    <div
      v-else-if="panelOpen"
      role="status"
      data-testid="settings-search-results"
      class="absolute inset-x-0 top-full z-40 mt-1.5 rounded-control ring ring-default bg-default p-1.5 shadow-lg"
    >
      <p
        data-testid="settings-search-empty"
        class="px-3 py-4 text-center text-sm text-muted"
      >
        {{ t('settings.search.empty') }}
      </p>
    </div>
  </div>
</template>

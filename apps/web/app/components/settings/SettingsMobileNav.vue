<script setup lang="ts">
import type { DropdownMenuItem } from '@nuxt/ui'
import type { AccessIdentity } from '@/utils/accessPolicy'
import { settingsDomainForPath } from '@/composables/nav/settingsSections'
import { visibleSettingsDomains, type VisibleSettingsDomain } from '@/composables/nav/shellModules'
import SettingsSearch from '@/components/settings/SettingsSearch.vue'

// Compact mobile settings navigation: one 44px domain switcher dropdown (Platform 6 + Apps 8, respecting dynamic
// single-app labels) paired with a compact search toggle that reveals instant settings search directly underneath.
const props = defineProps<{ identity?: AccessIdentity }>()

const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const searchOpen = ref(false)

const domains = computed(() => visibleSettingsDomains(props.identity))
const currentDomainMeta = computed(() => settingsDomainForPath(route.path))
const currentEntry = computed(() =>
  currentDomainMeta.value ? domains.value.find(entry => entry.domain.id === currentDomainMeta.value!.id) : undefined,
)

const currentDomainLabel = computed(() => (currentEntry.value ? t(currentEntry.value.labelKey) : t('nav.settings')))
const currentDomainIcon = computed(() => currentEntry.value?.domain.icon ?? 'i-lucide-settings')

function toDomainMenuItem(entry: VisibleSettingsDomain): DropdownMenuItem {
  const isActive = currentEntry.value?.domain.id === entry.domain.id
  return {
    label: t(entry.labelKey),
    icon: entry.domain.icon,
    to: entry.to,
    active: isActive,
    ...(isActive ? { 'aria-current': 'page' as const } : {}),
    'data-testid': `settings-mobile-nav-${entry.domain.id}`,
  }
}

const domainMenuItems = computed<DropdownMenuItem[][]>(() => {
  const platform = domains.value.filter(entry => entry.domain.group === 'platform').map(toDomainMenuItem)
  const apps = domains.value.filter(entry => entry.domain.group === 'apps').map(toDomainMenuItem)
  const groups: DropdownMenuItem[][] = []
  if (platform.length) groups.push([{ type: 'label', label: t('settings.domains.groups.platform') }, ...platform])
  if (apps.length) groups.push([{ type: 'label', label: t('settings.domains.groups.apps') }, ...apps])
  return groups
})

watch(() => route.path, () => { searchOpen.value = false })
</script>

<template>
  <nav
    v-if="domains.length"
    :aria-label="t('nav.settings')"
    data-testid="settings-mobile-nav"
    class="grid min-w-0 max-w-full gap-2"
  >
    <div class="flex min-w-0 max-w-full items-center gap-2">
      <div class="min-w-0 flex-1">
        <UDropdownMenu
          :items="domainMenuItems"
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
            :icon="currentDomainIcon"
            :label="currentDomainLabel"
            trailing-icon="i-lucide-chevron-down"
            :disabled="!hydrated"
            :aria-label="`${t('nav.settings')}: ${currentDomainLabel}`"
            data-testid="settings-mobile-page-trigger"
            class="min-h-[44px] w-full justify-between px-3.5"
            :ui="{ label: 'min-w-0 flex-1 truncate text-start', trailingIcon: 'shrink-0 text-muted' }"
          />
          <template #item-trailing="{ active }">
            <UIcon v-if="active" name="i-lucide-check" class="size-4 shrink-0 text-highlighted" aria-hidden="true" />
          </template>
        </UDropdownMenu>
      </div>
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        icon="i-lucide-search"
        :aria-label="t('settings.search.label')"
        :aria-expanded="searchOpen ? 'true' : 'false'"
        :disabled="!hydrated"
        data-testid="settings-mobile-search-trigger"
        class="min-h-[44px] min-w-[44px] shrink-0 justify-center px-0"
        @click="searchOpen = !searchOpen"
      />
    </div>
    <SettingsSearch
      v-if="searchOpen"
      :identity="props.identity"
      @navigate="searchOpen = false"
    />
  </nav>
</template>

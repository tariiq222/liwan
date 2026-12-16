<script setup lang="ts">
import { createReusableTemplate } from '@vueuse/core'
import type { ShellNavigationLink, ShellQuickItem } from '../../types/shell'

// A run of sidebar rows under an optional heading. A row with `children` is a branch: its button opens and closes
// the nested rows, and the branch that holds the current page opens by itself. In the icon strip a branch opens a
// flyout beside its icon instead, and a small arrow on the icon's corner says so. Props only: the app supplies the rows.
const props = withDefaults(defineProps<{
  /** Accessible name of the group (the heading when there is one). */
  label: string
  title?: string
  /** An icon-only link at the end of the heading (the pinned list's edit link); `label` is its accessible name and tooltip. */
  action?: { label: string; to: string; icon: string }
  items: ShellNavigationLink[]
  /** Prefix of every row's test id, so the drawer copy and the column never share one. */
  testIdPrefix?: string
  /** False only while the page is still hydrating; branch buttons stay disabled until then. */
  hydrated?: boolean
}>(), { hydrated: true })
const emit = defineEmits<{ navigate: [item: ShellQuickItem] }>()
const collapsed = useSidebarCollapsed()
const { localeProperties } = useI18n()
const inlineEnd = computed(() => (localeProperties.value.dir === 'rtl' ? 'left' : 'right'))
const [DefineRows, ReuseRows] = createReusableTemplate<{ rows: ShellNavigationLink[]; path: string[]; inPopover?: boolean; closePopover?: () => void }>()
const selected = (row: ShellNavigationLink): boolean => !!row.active || !!row.children?.some(selected)
const opened = ref(new Set<string>())
const keyOf = (path: string[]) => path.join('/')
function openSelected(rows: ShellNavigationLink[], parent: string[]) {
  for (const row of rows) {
    if (!row.children?.length) continue
    const path = [...parent, row.id]
    if (selected(row)) opened.value.add(keyOf(path))
    openSelected(row.children, path)
  }
}
// The branch with the current page opens whenever the rows change (a route change rebuilds them).
watch(() => props.items, items => openSelected(items, []), { immediate: true })
function toggle(path: string[]) {
  const key = keyOf(path)
  if (opened.value.has(key)) opened.value.delete(key)
  else opened.value.add(key)
}
function onNavigate(item: ShellQuickItem, closePopover?: () => void) {
  closePopover?.()
  emit('navigate', item)
}
const testId = (row: ShellNavigationLink) => `${props.testIdPrefix ?? ''}${row.testId}`
</script>

<template>
  <DefineRows v-slot="{ rows, path, inPopover, closePopover }">
    <template v-for="row in rows" :key="row.id">
      <template v-if="row.children?.length">
        <UPopover
          v-if="collapsed && !inPopover"
          :content="{ side: inlineEnd, align: 'start', sideOffset: 10 }"
          :ui="{ content: 'min-w-52 p-1.5' }"
        >
          <template #default="{ open }">
            <ShellTip :label="row.label" :disabled="open">
              <button
                type="button"
                class="liwan-side-row"
                :data-active="selected(row) ? 'true' : undefined"
                :aria-label="row.label"
                :data-testid="testId(row)"
                :disabled="!props.hydrated"
              >
                <span data-slot="icon" aria-hidden="true">
                  <UIcon :name="row.icon" class="liwan-shell-icon" />
                  <span class="liwan-side-marker"><UIcon name="i-lucide-chevron-right" class="rtl:rotate-180" /></span>
                </span>
                <span data-slot="label">{{ row.label }}</span>
              </button>
            </ShellTip>
          </template>
          <template #content="{ close }">
            <div class="liwan-side-branch-menu" :data-testid="`${props.testIdPrefix ?? ''}submenu-${[...path, row.id].join('-')}`" role="group" :aria-label="row.label">
              <p class="liwan-side-branch-title">{{ row.label }}</p>
              <ReuseRows :rows="row.children" :path="[...path, row.id]" :in-popover="true" :close-popover="close" />
            </div>
          </template>
        </UPopover>
        <template v-else>
          <ShellTip :label="row.label" :disabled="inPopover">
            <button
              type="button"
              class="liwan-side-row"
              :data-active="selected(row) && !opened.has(keyOf([...path, row.id])) ? 'true' : undefined"
              :aria-expanded="opened.has(keyOf([...path, row.id]))"
              :aria-label="row.label"
              :data-testid="testId(row)"
              :disabled="!props.hydrated"
              @click="toggle([...path, row.id])"
            >
              <span data-slot="icon" aria-hidden="true"><UIcon :name="row.icon" class="liwan-shell-icon" /></span>
              <span data-slot="label">{{ row.label }}</span>
              <UIcon data-slot="chevron" name="i-lucide-chevron-down" class="size-4 shrink-0" aria-hidden="true" />
            </button>
          </ShellTip>
          <div v-if="opened.has(keyOf([...path, row.id]))" class="liwan-side-branch" :data-testid="`${props.testIdPrefix ?? ''}submenu-${[...path, row.id].join('-')}`">
            <ReuseRows :rows="row.children" :path="[...path, row.id]" :in-popover="inPopover" :close-popover="closePopover" />
          </div>
        </template>
      </template>
      <ShellNavRow v-else :item="row" :test-id="testId(row)" :tip="!inPopover" @navigate="onNavigate($event, closePopover)" />
    </template>
  </DefineRows>
  <div class="liwan-side-group" role="group" :aria-label="props.title || props.label">
    <div v-if="props.title" class="liwan-side-heading">
      <h3>{{ props.title }}</h3>
      <NuxtLink v-if="props.action" :to="props.action.to" class="liwan-side-action" :aria-label="props.action.label" :title="props.action.label" data-testid="side-section-action">
        <UIcon :name="props.action.icon" class="size-4" aria-hidden="true" />
      </NuxtLink>
    </div>
    <ReuseRows :rows="props.items" :path="[]" />
  </div>
</template>

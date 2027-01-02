<script setup lang="ts">
import type { Component } from 'vue'
import type { RouteLocationRaw } from 'vue-router'
import NotificationsPanel from '@/components/notifications/NotificationsPanel.vue'
import { assistantBodyView, useAssistantSheet } from '@/composables/useAssistantSheet'
import { useShellModel } from '@/composables/useShellModel'
import { ASSISTANT_PANEL, NOTIFICATIONS_PANEL, slideOverId, useSlideOver } from '@/composables/useSlideOver'

// Hosts the top bar's two panels, split by mode: `overlay` hosts the floating notifications panel (closes on route
// change) and `dock` hosts the docked AI side panel (persists across route navigation and closes when navigating to
// `/ai` or losing permission). One panel is open at a time via `useSlideOver`. The assistant's body is declared by its
// application and loads lazily (R3: the shell imports no application code); it stays mounted after its first open so a
// half-typed message survives closing.
const props = withDefaults(defineProps<{ mode?: 'overlay' | 'dock' }>(), { mode: 'overlay' })
const { t } = useI18n()
const route = useRoute()
const slideOver = useSlideOver()
const assistant = useAssistantSheet()
const { activeModule } = useShellModel()

const ownsPanel = (id: string | null) => (props.mode === 'dock' ? id === ASSISTANT_PANEL : id === NOTIFICATIONS_PANEL)

interface HostedPanel { id: string; title: string; allTo: RouteLocationRaw; allLabel: string; body: Component; flush?: boolean; keep?: boolean; icon?: string }
const hosted = computed<HostedPanel[]>(() => props.mode === 'dock'
  ? (assistant.surface.value && assistant.showButton.value
      ? [{ id: ASSISTANT_PANEL, title: t(assistant.surface.value.labelKey), allTo: assistant.fullPageTo(activeModule.value), allLabel: t('nav.assistantSheet.openFullPage'), body: assistantBodyView(assistant.surface.value), flush: true, keep: true, icon: 'i-lucide-sparkles' }]
      : [])
  : [{ id: NOTIFICATIONS_PANEL, title: t('notifications.title'), allTo: '/notifications', allLabel: t('nav.panel.openAll'), body: NotificationsPanel }])

const openedBefore = ref(new Set<string>())
const mounted = computed(() => hosted.value.filter(panel => slideOver.open.value === panel.id || (panel.keep && openedBefore.value.has(panel.id))))
watch(slideOver.open, (id) => {
  if (!id || !ownsPanel(id)) return
  openedBefore.value.add(id)
  void nextTick(() => focusInto(id))
}, { flush: 'post' })

// The assistant's message field takes focus; any other panel takes focus itself so keyboard and screen-reader users
// land inside it, and Escape or the close button return them to the button that opened it.
function focusInto(id: string) {
  if (typeof document === 'undefined') return
  const panel = document.getElementById(slideOverId(id))
  const field = id === ASSISTANT_PANEL ? panel?.querySelector<HTMLElement>('textarea, input:not([type="hidden"]), [contenteditable="true"]') : null
  ;(field ?? panel)?.focus({ preventScroll: true })
}
// The body of the assistant arrives after the panel opens; focus moves on to its field once it is there.
if (props.mode === 'dock') {
  watch(assistant.bodyLoaded, (loaded) => {
    if (loaded && slideOver.open.value === ASSISTANT_PANEL) focusInto(ASSISTANT_PANEL)
  })
}

function closePanel(id: string) {
  if (slideOver.open.value === id) slideOver.close()
}

// Overlay notifications close on route change without pulling focus back from the new page; the docked assistant stays
// open across ordinary page navigation and closes only when no longer hosted (e.g. reaching `/ai` or losing access).
if (props.mode === 'overlay') {
  watch(() => route.fullPath, () => {
    if (slideOver.open.value === NOTIFICATIONS_PANEL) slideOver.close({ restoreFocus: false })
  })
}
watch(() => ownsPanel(slideOver.open.value) && !hosted.value.some(panel => panel.id === slideOver.open.value), (gone) => {
  if (gone) slideOver.close({ restoreFocus: false })
})
</script>

<template>
  <ShellSlideOver
    v-for="panel in mounted"
    :id="slideOverId(panel.id)"
    :key="panel.id"
    :open="slideOver.open.value === panel.id"
    :docked="props.mode === 'dock'"
    :title="panel.title"
    :close-label="t('nav.panel.close')"
    :all-to="panel.allTo"
    :all-label="panel.allLabel"
    :flush="panel.flush"
    @close="closePanel(panel.id)"
  >
    <template v-if="panel.icon" #lead><ShellAppTile :icon="panel.icon" :size="props.mode === 'dock' ? 'sm' : 'md'" /></template>
    <component :is="panel.body" />
  </ShellSlideOver>
</template>

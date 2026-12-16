<script setup lang="ts">
import type { SlideoverProps } from '@nuxt/ui'
import { useMediaQuery } from '@vueuse/core'
import AppSidebar from '@/components/shell/AppSidebar.vue'
import { useApplicationNavigation } from '@/composables/useApplicationNavigation'

// The phone drawer behind «المزيد»: the sidebar content of the desktop column without the brand and the core row (the
// tab bar carries those): the organisation, the applications or the open application's links, and the three general
// destinations fixed at the bottom, from the inline-start side. Its title names the open application, or the
// applications in the day mode. The header and the body's top padding are slimmed so a phone's screen holds an application's whole menu. It closes after a navigation, on a route change and when the screen grows past the phone width.
const open = defineModel<boolean>('open', { default: false })
const { t, localeProperties } = useI18n()
const route = useRoute()
const navigation = useApplicationNavigation()
const desktop = useMediaQuery('(min-width: 768px)', { ssrWidth: 1024 })
const title = computed(() => navigation.mode.value === 'app' && navigation.item.value ? navigation.item.value.label : t('nav.apps'))
const dialogContent = computed<NonNullable<SlideoverProps['content']> & { id: string }>(() => ({ id: 'mobile-navigation' }))
watch(desktop, value => { if (value) open.value = false })
watch(() => route.fullPath, () => { open.value = false })
</script>

<template>
  <USlideover v-model:open="open" :side="localeProperties.dir === 'rtl' ? 'right' : 'left'" :title="title" :description="t('nav.navigation')" :content="dialogContent" :ui="{ content: 'liwan-mobile-menu', overlay: 'liwan-mobile-menu-overlay', header: 'min-h-12 py-2', body: 'flex min-h-0 flex-col overflow-hidden pt-2' }">
    <template #body>
      <AppSidebar surface="drawer" @navigate="open = false" />
    </template>
  </USlideover>
</template>

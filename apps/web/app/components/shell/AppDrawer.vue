<script setup lang="ts">
import type { SlideoverProps } from '@nuxt/ui'
import { useMediaQuery } from '@vueuse/core'
import AppSidebar from '@/components/shell/AppSidebar.vue'

// The tab bar and the tablet rail open the same labelled navigation, with settings and help in the footer.
// Keep it open across the phone/tablet breakpoint; only the full sidebar makes the drawer redundant.

const open = defineModel<boolean>('open', { default: false })
const { t, localeProperties } = useI18n()
const route = useRoute()
const desktop = useMediaQuery('(min-width: 1100px)', { ssrWidth: 1024 })
const dialogContent = computed<NonNullable<SlideoverProps['content']> & { id: string }>(() => ({ id: 'mobile-navigation' }))
watch(desktop, value => { if (value) open.value = false })
watch(() => route.fullPath, () => { open.value = false })
</script>

<template>
  <USlideover v-model:open="open" :side="localeProperties.dir === 'rtl' ? 'right' : 'left'" :title="t('nav.navigation')" :description="t('nav.apps')" :content="dialogContent" :ui="{ content: 'liwan-mobile-menu', overlay: 'liwan-mobile-menu-overlay', header: 'py-1', description: 'sr-only', close: 'liwan-mobile-menu-close', body: 'flex min-h-0 flex-col overflow-hidden pt-2' }">
    <template #body>
      <AppSidebar surface="drawer" @navigate="open = false" />
    </template>
  </USlideover>
</template>

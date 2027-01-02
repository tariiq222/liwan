<script setup lang="ts">
import { useMediaQuery } from '@vueuse/core'
import AiRunList from '@/components/ai/AiRunList.vue'
import { useAiMemory } from '@/composables/ai/useAiMemory'
import { useAiConversation } from '@/composables/useAiConversation'
import { useAssistantSheet } from '@/composables/useAssistantSheet'

// The unified Mode 2 AI sidebar rendered by `AppSidebar` on `/ai` and `/ai/memory` at full desktop widths (>= 1100px),
// replacing the standard workspace sidebar so there is never a double sidebar. Below 1100px (tablet icon rail + phone)
// `pages/ai/index.vue` mounts the inline disclosure instead, guaranteeing strictly one history list at every viewport.
const route = useRoute()
const { t } = useI18n()
const hydrated = useHydrated()
const config = useRuntimeConfig()
const { can } = useAccess()
const sheet = useAssistantSheet()
const { requestNew } = useAiConversation()
const isDesktop = useMediaQuery('(min-width: 1100px)', { ssrWidth: 1280 })
const aiEnabled = computed(() => Boolean(config.public.aiEnabled))
const showArchived = ref(false)

const appsTo = computed(() => sheet.lastNonAiPath?.value || '/')
const memoryEnabled = computed(() => hydrated.value && isDesktop.value && aiEnabled.value && can('ai.use'))
const { data: memory } = useAiMemory(memoryEnabled)
const memoryCount = computed(() => memory.value?.total ?? 0)
</script>

<template>
  <aside
    v-if="isDesktop"
    class="liwan-sidebar liwan-print-hide"
    data-testid="application-navigation"
    data-surface="sidebar"
    data-mode="ai"
    :aria-label="t('ai.title')"
  >
    <NuxtLink to="/ai" class="liwan-side-brand" :aria-label="t('ai.title')">
      <SharedBrandWordmark size="lg" mark-only />
      <span class="liwan-side-brand-copy">
        <span class="liwan-side-brand-name">{{ t('ai.title') }}</span>
      </span>
    </NuxtLink>

    <AiRunList v-if="aiEnabled" v-model:archived="showArchived" class="min-h-0 flex-1" @new="requestNew" />

    <div class="liwan-side-footer">
      <div class="liwan-side-foot-bar" role="group" :aria-label="t('nav.footerShortcuts')">
        <NuxtLink
          :to="appsTo"
          class="liwan-core-app"
          :aria-label="t('nav.allApps')"
          data-testid="ai-sidebar-apps"
        >
          <UIcon name="i-lucide-layout-grid" aria-hidden="true" />
          <span data-slot="caption" aria-hidden="true">{{ t('nav.allAppsCaption') }}</span>
        </NuxtLink>

        <NuxtLink
          to="/ai/memory"
          class="liwan-core-app"
          :data-active="route.path === '/ai/memory' ? 'true' : undefined"
          :aria-current="route.path === '/ai/memory' ? 'page' : undefined"
          :aria-label="t('ai.memory.title')"
          data-testid="ai-memory-link"
        >
          <UIcon name="i-lucide-brain" aria-hidden="true" />
          <span data-slot="caption" aria-hidden="true">{{ t('ai.memory.title') }}</span>
          <span v-if="memoryCount > 0" data-slot="badge" dir="ltr">{{ memoryCount }}</span>
        </NuxtLink>

        <button
          type="button"
          class="liwan-core-app"
          :disabled="!hydrated"
          :data-active="showArchived ? 'true' : undefined"
          :aria-pressed="showArchived"
          :aria-label="t('ai.history.views.archived')"
          data-testid="ai-view-archived"
          @click="showArchived = !showArchived"
        >
          <UIcon name="i-lucide-archive" aria-hidden="true" />
          <span data-slot="caption" aria-hidden="true">{{ t('ai.history.views.archived') }}</span>
        </button>
      </div>
    </div>
  </aside>
</template>

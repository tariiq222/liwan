<script setup lang="ts">
import type { IconTint } from '@liwan/ui/app/types/shell'
import { useMessageTemplates } from '@/composables/settings/useMessageTemplates'

interface AppPresentation {
  icon: string
  tint: IconTint
}

const APP_META: Record<string, AppPresentation> = {
  finance: { icon: 'i-lucide-receipt', tint: 'emerald' },
  subscriptions: { icon: 'i-lucide-repeat', tint: 'blue' },
  sales: { icon: 'i-lucide-file-text', tint: 'amber' },
  helpdesk: { icon: 'i-lucide-life-buoy', tint: 'teal' },
  meetings: { icon: 'i-lucide-calendar', tint: 'indigo' },
}
const DEFAULT_APP_META: AppPresentation = { icon: 'i-lucide-mail', tint: 'ink' }

const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const { data, isLoading, error, refetch } = useMessageTemplates()

const isEn = computed(() => locale.value === 'en')
const items = computed(() => data.value?.items ?? [])
const appOptions = computed(() => {
  const seen = new Set<string>()
  const result: string[] = []
  for (const item of items.value) {
    if (!seen.has(item.app)) {
      seen.add(item.app)
      result.push(item.app)
    }
  }
  return result
})

const selectedApp = ref<string>('all')
watch(appOptions, (apps) => {
  if (selectedApp.value !== 'all' && !apps.includes(selectedApp.value)) {
    selectedApp.value = 'all'
  }
})

const filteredItems = computed(() =>
  selectedApp.value === 'all'
    ? items.value
    : items.value.filter(item => item.app === selectedApp.value),
)

const hasStateFrame = computed(() => isLoading.value || Boolean(error.value) || items.value.length === 0)

function appMeta(app: string): AppPresentation {
  return APP_META[app] ?? DEFAULT_APP_META
}

function appLabel(app: string): string {
  const key = `settings.messageTemplates.apps.${app}`
  return te(key) ? t(key) : app
}
</script>

<template>
  <SharedSettingsNavList
    id="templates"
    class="liwan-settings-anchor"
    :title="t('settings.messageTemplates.title')"
    :description="t('settings.messageTemplates.description')"
    test-id="message-templates-list"
  >
    <div :class="hasStateFrame ? 'p-(--liwan-card-pad)' : undefined">
      <SharedPageState
        :loading="isLoading"
        :error="error"
        :empty="items.length === 0"
        :empty-text="t('settings.messageTemplates.empty')"
        empty-icon="i-lucide-mail"
        @retry="refetch()"
      >
        <div
          v-if="appOptions.length > 1"
          role="group"
          :aria-label="t('settings.messageTemplates.title')"
          class="flex flex-wrap items-center gap-1.5 bg-elevated/30 px-(--liwan-card-pad) py-3"
        >
          <UButton
            type="button"
            size="xs"
            :color="selectedApp === 'all' ? 'primary' : 'neutral'"
            :variant="selectedApp === 'all' ? 'soft' : 'ghost'"
            :aria-pressed="selectedApp === 'all'"
            :disabled="!hydrated"
            data-testid="message-templates-filter-all"
            @click="selectedApp = 'all'"
          >
            {{ t('settings.messageTemplates.allApps') }}
          </UButton>
          <UButton
            v-for="app in appOptions"
            :key="app"
            type="button"
            size="xs"
            :color="selectedApp === app ? 'primary' : 'neutral'"
            :variant="selectedApp === app ? 'soft' : 'ghost'"
            :aria-pressed="selectedApp === app"
            :disabled="!hydrated"
            :data-testid="`message-templates-filter-${app}`"
            @click="selectedApp = app"
          >
            {{ appLabel(app) }}
          </UButton>
        </div>

        <SharedSettingsNavRow
          v-for="item in filteredItems"
          :key="item.key"
          :label="isEn ? item.title_en : item.title_ar"
          :summary="isEn ? item.description_en : item.description_ar"
          :icon="appMeta(item.app).icon"
          :tint="appMeta(item.app).tint"
          :to="`/settings/messaging/templates/${encodeURIComponent(item.key)}`"
          :test-id="`message-template-row-${item.key}`"
        >
          <template #trailing>
            <SharedStatusBadge
              :tone="item.is_customized ? 'info' : 'neutral'"
              :label="t(item.is_customized ? 'settings.messageTemplates.customized' : 'settings.messageTemplates.default')"
            />
          </template>
        </SharedSettingsNavRow>
      </SharedPageState>
    </div>
  </SharedSettingsNavList>
</template>

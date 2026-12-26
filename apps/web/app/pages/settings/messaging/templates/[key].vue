<script setup lang="ts">
import type { MessageTemplate } from '@liwan/contracts'
import MessageTemplateEditor from '@/components/settings/MessageTemplateEditor.vue'
import { useMessageTemplate } from '@/composables/settings/useMessageTemplates'

// Customer-facing message template live editor: gated by `mail.templates.manage`. Uses SharedSettingsPage so
// SharedSettingsCard registers with the page's SharedSettingsSaveBar (save/revert/409 reload/unsaved guard).
const route = useRoute()
const { t, locale } = useI18n()
const { can } = useAccess()

const templateKey = computed(() => String(route.params.key || ''))
const canEdit = computed(() => can('mail.templates.manage'))
const isEn = computed(() => locale.value === 'en')

const { data: template, isLoading, error, refetch } = useMessageTemplate(templateKey, canEdit)

const pageTitle = computed(() => {
  if (!template.value) return t('settings.messageTemplates.title')
  return isEn.value ? template.value.title_en : template.value.title_ar
})

const pageDescription = computed(() => {
  if (!template.value) return t('settings.messageTemplates.description')
  return isEn.value ? template.value.description_en : template.value.description_ar
})

async function reloadTemplate(): Promise<MessageTemplate> {
  const result = await refetch()
  if (result.isError) throw result.error
  if (!result.data) throw new Error('Template unavailable')
  return result.data
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader
      :title="pageTitle"
      :description="pageDescription"
      icon="i-lucide-mail"
      :back-to="{ path: '/settings/messaging', query: { tab: 'reminders' } }"
      :back-label="t('settings.domains.messaging.title')"
    />
    <SharedForbiddenState v-if="!canEdit" :description="t('settings.messageTemplates.errors.forbidden')" />
    <SharedPageState
      v-else
      :loading="isLoading"
      :error="error"
      :empty="!template"
      @retry="refetch()"
    >
      <MessageTemplateEditor
        v-if="template"
        :key="template.key"
        :template="template"
        :can-edit="canEdit"
        :reload-template="reloadTemplate"
      />
    </SharedPageState>
  </SharedSettingsPage>
</template>

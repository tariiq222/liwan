<script setup lang="ts">
import { platformAttentionSchema, type PlatformAttentionItem } from '@liwan/commercial-contracts/platform/read'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { ATTENTION_STYLE, attentionCode, attentionLinks, attentionMessage } from './attentionView'

const TONE_CLASS = { destructive: 'text-error', warning: 'text-warning', info: 'text-info' } as const

const { t, te } = useI18n()
const { data, error, status, refresh } = usePlatformCenterApi('/attention', platformAttentionSchema, { lazy: true })

/** A translated label, or the value itself when this build has no text for it. */
const labelled = (key: string, fallback: string) => (te(key) ? t(key) : fallback)
const rows = computed(() => {
  const now = new Date()
  return (data.value?.items ?? []).map((item, index) => {
    const message = attentionMessage(item, now)
    const key = `platformCenterHealth.attention.kinds.${message.key}`
    const duration = message.days === null ? '' : t('platformCenterHealth.attention.duration', { count: message.days }, message.days)
    return {
      id: `${index}:${item.kind}`, item, ...ATTENTION_STYLE[item.kind], links: attentionLinks(item),
      name: item.kind === 'service_down' ? labelled(`platformCenterHealth.components.${item.name}`, item.name) : item.name,
      sentence: te(key) ? t(key, { duration }) : item.kind,
      code: codeLabel(item),
    }
  })
})
function codeLabel(item: PlatformAttentionItem): string | null {
  const code = attentionCode(item)
  return code === null ? null : labelled(`platformCenterOperations.types.${code}`, code)
}
</script>

<template>
  <SharedRecordSection variant="list" :title="t('platformCenterHealth.attention.title')" data-testid="platform-attention">
    <SharedPageState :loading="status === 'pending' && !data" :error="error" @retry="refresh">
      <SharedEmptyState v-if="!rows.length" compact :title="t('platformCenterHealth.attention.empty')" />
      <template v-else>
        <div v-for="row in rows" :key="row.id" class="flex flex-wrap items-center gap-x-4 gap-y-2 px-(--liwan-card-pad) py-3" data-testid="attention-item" :data-kind="row.item.kind">
          <UIcon :name="row.icon" class="size-5 shrink-0" :class="TONE_CLASS[row.tone]" aria-hidden="true" />
          <div class="min-w-0 flex-1 basis-56">
            <p class="truncate font-medium text-highlighted"><bdi>{{ row.name }}</bdi></p>
            <p class="text-sm text-muted">{{ row.sentence }}</p>
            <p v-if="row.code" class="text-xs text-muted"><bdi>{{ row.code }}</bdi></p>
          </div>
          <div v-if="row.links.operation || row.links.workspace" class="flex flex-wrap gap-2">
            <UButton v-if="row.links.operation" :to="row.links.operation" color="neutral" variant="outline" size="xs" :label="t('platformCenterHealth.attention.openOperation')" />
            <UButton v-if="row.links.workspace" :to="row.links.workspace" color="neutral" variant="outline" size="xs" :label="t('platformCenterHealth.attention.openWorkspace')" />
          </div>
        </div>
        <p v-if="data && data.total > data.items.length" class="px-(--liwan-card-pad) py-3 text-sm text-muted">
          {{ t('platformCenterHealth.attention.shown', { shown: data.items.length, total: data.total }) }}
        </p>
      </template>
    </SharedPageState>
  </SharedRecordSection>
</template>

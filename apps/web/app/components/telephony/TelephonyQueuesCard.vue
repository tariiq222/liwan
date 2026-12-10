<script setup lang="ts">
import { useTelephonyQueuesQuery } from '@/composables/telephony/queuePresentation'

/*
 * The queues card of the telephony settings: the company's call queues with their internal number, distribution
 * strategy and members. Adding opens the route-backed create panel at `/settings/apps/telephony/queues/new`; editing
 * opens the full page at `/settings/apps/telephony/queues/<id>/edit`.
 */
defineProps<{ id: string; canEdit: boolean }>()
const { t } = useI18n()
const hydrated = useHydrated()
const queues = useTelephonyQueuesQuery()
const rows = computed(() => queues.data.value?.items ?? [])
</script>

<template>
  <SharedRecordSection
    :id="id"
    variant="panel"
    class="liwan-settings-anchor"
    :title="t('telephony.settings.queues')"
    :description="t('telephony.settings.queuesHint')"
    data-testid="telephony-queues-card"
  >
    <template #actions>
      <UButton
        v-if="canEdit"
        to="/settings/apps/telephony/queues/new"
        icon="i-lucide-plus"
        :disabled="!hydrated"
        :label="t('telephony.queue.add')"
        data-testid="telephony-queue-add"
      />
    </template>

    <SharedPageState :loading="queues.isLoading.value" :error="queues.data.value ? null : queues.error.value" @retry="queues.refetch">
      <ul v-if="rows.length" class="grid gap-(--liwan-gap-card)" data-testid="telephony-queues">
        <SharedSubCard v-for="queue in rows" :key="queue.id" as="li" :data-testid="`telephony-queue-${queue.id}`">
          <div class="flex flex-wrap items-start justify-between gap-2">
            <div class="grid min-w-0 flex-1 gap-1">
              <div class="flex flex-wrap items-center gap-2">
                <span class="text-sm font-semibold text-highlighted">{{ queue.name }}</span>
                <bdi dir="ltr" class="text-sm tabular-nums text-toned">{{ queue.number }}</bdi>
                <SharedStatusBadge v-if="!queue.active" tone="neutral" :label="t('telephony.queue.inactive')" />
              </div>
              <p class="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted">
                <span>{{ t(`telephony.queue.strategy.${queue.strategy}`) }}</span>
                <span aria-hidden="true">·</span>
                <span>{{ t('telephony.queue.membersTotal', { total: queue.members.length }) }}</span>
              </p>
            </div>
            <UButton
              v-if="canEdit"
              size="sm"
              color="neutral"
              variant="outline"
              icon="i-lucide-pencil"
              :to="`/settings/apps/telephony/queues/${queue.id}/edit`"
              :disabled="!hydrated"
              :label="t('app.edit')"
              :data-testid="`telephony-queue-edit-${queue.id}`"
            />
          </div>
        </SharedSubCard>
      </ul>

      <SharedEmptyState
        v-else
        icon="i-lucide-users"
        :title="t('telephony.queue.empty')"
        :description="t('telephony.queue.emptyHint')"
        data-testid="telephony-queues-empty"
      >
        <template v-if="canEdit" #action>
          <UButton
            to="/settings/apps/telephony/queues/new"
            icon="i-lucide-plus"
            :disabled="!hydrated"
            :label="t('telephony.queue.add')"
            data-testid="telephony-queue-add-empty"
          />
        </template>
      </SharedEmptyState>
    </SharedPageState>
  </SharedRecordSection>
</template>

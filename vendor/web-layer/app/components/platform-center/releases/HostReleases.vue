<script setup lang="ts">
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import { platformHostReleaseListSchema } from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { hostState, shortCommit } from './releaseViews'

const props = defineProps<{ page: number }>()
const emit = defineEmits<{ 'update:page': [page: number] }>()
const { t } = useI18n()
const { data, error, status, refresh } = usePlatformCenterApi('/releases/hosts', platformHostReleaseListSchema, {
  query: () => ({ page: props.page > 1 ? props.page : undefined }),
  lazy: true,
})
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / (data.value?.page_size ?? 1))))
const staleMinutes = computed(() => Math.floor((data.value?.stale_after_seconds ?? 0) / 60))
const at = (value: string) => formatDateTime(value, BUSINESS_TIME_ZONE)
</script>

<template>
  <SharedRecordSection :title="t('platformCenterReleases.hosts.title')" :description="t('platformCenterReleases.hosts.hint')">
    <SharedPageState :loading="status === 'pending' && !data" :error="error" @retry="refresh">
      <template v-if="data">
        <SharedEmptyState v-if="!data.items.length" compact :title="t(data.note ? `platformCenterReleases.hosts.notes.${data.note}` : 'platformCenter.common.empty')" />
        <p v-if="data.truncated" class="text-sm text-warning">{{ t('platformCenterReleases.hosts.truncated') }}</p>
        <SharedRecordSection v-for="host in data.items" :key="host.host_id" variant="list" :title="host.host_id" :data-testid="`host-${host.host_id}`">
          <template #actions>
            <SharedStatusBadge :tone="hostState(host).tone" :icon="hostState(host).icon" :label="t(`platformCenterReleases.hosts.states.${hostState(host).state}`)" />
          </template>
          <p class="px-(--liwan-card-pad) py-3 text-sm text-muted">
            <template v-if="host.observed_at">{{ t('platformCenterReleases.hosts.observedAt') }}: <time :datetime="host.observed_at">{{ at(host.observed_at) }}</time></template>
            <template v-else>{{ t('platformCenterReleases.hosts.unreadableHint') }}</template>
            <span v-if="host.stale && host.observed_at" class="block text-warning">{{ t('platformCenterReleases.hosts.staleHint', { minutes: staleMinutes }) }}</span>
          </p>
          <div v-for="pool in host.pools" :key="pool.pool_id" class="space-y-2 px-(--liwan-card-pad) py-3">
            <h3 class="text-sm font-medium text-highlighted">{{ t('platformCenterReleases.hosts.pool', { id: pool.pool_id }) }}</h3>
            <dl class="grid gap-x-4 gap-y-1 text-sm sm:grid-cols-[max-content_minmax(0,1fr)]">
              <dt class="text-muted">{{ t('platformCenterReleases.hosts.served') }}</dt>
              <dd class="min-w-0 break-all">
                <template v-if="pool.served"><bdi dir="ltr">{{ shortCommit(pool.served.commit) }} · {{ pool.served.ref }}</bdi> · <time :datetime="pool.served.at">{{ at(pool.served.at) }}</time></template>
                <template v-else>{{ t('platformCenterReleases.hosts.none') }}</template>
              </dd>
              <template v-if="pool.run">
                <dt class="text-muted">{{ t('platformCenterReleases.hosts.run') }}</dt>
                <dd class="min-w-0 break-all"><bdi dir="ltr">{{ shortCommit(pool.run.commit) }} · {{ pool.run.ref }} · {{ pool.run.phase }}</bdi> · <time :datetime="pool.run.updatedAt">{{ at(pool.run.updatedAt) }}</time></dd>
              </template>
              <template v-if="pool.halted">
                <dt class="text-muted">{{ t('platformCenterReleases.hosts.halted') }}</dt>
                <dd class="text-error"><bdi dir="ltr">{{ pool.halted.code }}</bdi></dd>
              </template>
              <template v-if="pool.grace">
                <dt class="text-muted">{{ t('platformCenterReleases.hosts.grace') }}</dt>
                <dd class="min-w-0 break-all">
                  <bdi dir="ltr">{{ shortCommit(pool.grace.previous) }} → {{ shortCommit(pool.grace.commit) }}</bdi> · {{ t('platformCenterReleases.hosts.graceExpires') }} <time :datetime="pool.grace.expiresAt">{{ at(pool.grace.expiresAt) }}</time>
                </dd>
              </template>
            </dl>
          </div>
        </SharedRecordSection>
        <SharedPagination :page="props.page" :pages="pages" :disabled="status === 'pending'" @update:page="value => emit('update:page', value)" />
      </template>
    </SharedPageState>
  </SharedRecordSection>
</template>

<script setup lang="ts">
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE, platformDemoListSchema } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { DEMO_STATE_TONES, workspacePath } from './workspaces'

// The demo workspaces below the workspace list. Its pages have their own query key, so they never move the list above.
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const page = computed(() => Math.min(listPageNumber(route.query.demoPage), PLATFORM_READ_MAX_PAGE))
const { data, error, status, refresh } = usePlatformCenterApi('/demos', platformDemoListSchema, { query: () => ({ page: page.value }) })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE))
function setPage(next: number) {
  if (hydrated.value) void router.replace({ query: { ...route.query, demoPage: next > 1 ? String(next) : undefined } })
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterWorkspaces.demos.title')" data-testid="workspace-demos">
    <SharedPageState :loading="(status === 'idle' || status === 'pending') && !data" :error="error" :empty="!items.length" :empty-text="t('platformCenterWorkspaces.demos.notBuilt')" @retry="refresh">
      <ul class="divide-y divide-default">
        <li v-for="demo in items" :key="demo.slug" class="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 py-2.5 text-sm">
          <NuxtLink v-if="demo.workspace_id" :to="workspacePath(demo.workspace_id)" class="font-medium text-highlighted hover:underline"><bdi>{{ demo.slug }}</bdi></NuxtLink>
          <bdi v-else class="font-medium text-highlighted">{{ demo.slug }}</bdi>
          <span class="text-muted">{{ t('platformCenterWorkspaces.demos.created', { time: formatLiwanDateTime(demo.created_at) }) }}</span>
          <span v-if="demo.expires_at" class="text-muted">{{ t('platformCenterWorkspaces.demos.expires', { time: formatLiwanDateTime(demo.expires_at) }) }}</span>
          <span class="text-muted">{{ t('platformCenterWorkspaces.demos.extended', { count: demo.extended_count }) }}</span>
          <span v-if="demo.lead_id" class="text-muted">{{ t('platformCenterWorkspaces.demos.lead', { id: demo.lead_id }) }}</span>
          <SharedStatusBadge :tone="DEMO_STATE_TONES[demo.state]" :label="t(`platformCenterWorkspaces.demos.state.${demo.state}`)" />
        </li>
      </ul>
    </SharedPageState>
    <SharedPagination class="mt-3" :page="page" :pages="pages" :disabled="status === 'pending'" @update:page="setPage" />
  </SharedRecordSection>
</template>

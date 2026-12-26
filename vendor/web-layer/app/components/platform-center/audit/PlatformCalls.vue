<script setup lang="ts">
import type { TableColumn } from '@nuxt/ui'
import { BUSINESS_TIME_ZONE } from '@liwan/commercial-contracts'
import type { PlatformAuditEvent } from '@liwan/commercial-contracts/platform'
import { PLATFORM_READ_PAGE_SIZE, platformCallListSchema } from '@liwan/commercial-contracts/platform/read'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { usePlatformCenterApi } from '../../../composables/usePlatformCenterApi'
import { AUDIT_PATH, CALL_RESULT_TONE, callUserId } from './auditView'

const route = useRoute()
const router = useRouter()
const { t, te } = useI18n()
const hydrated = useHydrated()
const userId = computed(() => callUserId(route.query.user_id))
const page = computed(() => listPageNumber(singleQueryValue(route.query.page)))
const { data, error, status, refresh } = usePlatformCenterApi('/audit/platform-calls', platformCallListSchema, {
  query: () => ({ user_id: userId.value, page: page.value > 1 ? page.value : undefined }),
  lazy: true,
})
useLastPageClamp({ page: () => page.value, total: () => data.value?.total, pageSize: PLATFORM_READ_PAGE_SIZE })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE)))
function patch(change: Record<string, string | undefined>) {
  void router.replace({ path: AUDIT_PATH, query: { ...route.query, page: undefined, ...change } })
}
// The input keeps what is typed; the URL follows after a pause so each keystroke does not refetch.
const user = ref(userId.value ? String(userId.value) : '')
watch(userId, value => { user.value = value ? String(value) : '' })
const patchUser = useDebounceFn(() => patch({ user_id: callUserId(user.value) ? user.value.trim() : undefined }), 300)

/** A capability in words; one this build has no text for is shown as it is. */
const capabilityLabel = (capability: string) => (te(`platformCenter.capabilities.${capability}`) ? t(`platformCenter.capabilities.${capability}`) : capability)
const at = (value: string) => formatDateTime(value, BUSINESS_TIME_ZONE)
const response = (call: PlatformAuditEvent) => [call.status, call.code].filter(part => part !== null).join(' · ') || '—'
const columns = computed<TableColumn<PlatformAuditEvent>[]>(() => [
  { id: 'when', header: t('platformCenterAudit.when'), meta: { class: { th: 'w-44', td: 'w-44 whitespace-nowrap' } } },
  { id: 'user', header: t('platformCenterAudit.calls.user'), meta: { class: { th: 'w-24', td: 'w-24' } } },
  { id: 'capability', header: t('platformCenterAudit.calls.capability'), meta: { class: { th: 'w-48', td: 'w-48 whitespace-normal' } } },
  { id: 'route', header: t('platformCenterAudit.calls.route'), meta: { class: { th: 'w-44', td: 'w-44' } } },
  { id: 'target', header: t('platformCenterAudit.calls.target'), meta: { class: { th: 'min-w-40', td: 'min-w-40 whitespace-normal' } } },
  { id: 'result', header: t('platformCenterAudit.calls.result'), meta: { class: { th: 'w-32', td: 'w-32 whitespace-nowrap' } } },
  { id: 'response', header: t('platformCenterAudit.calls.response'), meta: { class: { th: 'w-40', td: 'w-40' } } },
])
</script>

<template>
  <SharedListCard>
    <template #filters>
      <SharedFilterBar embedded :active-count="userId ? 1 : 0" :disabled="!hydrated" @clear="patch({ user_id: undefined })">
        <SharedFilterField :label="t('platformCenterAudit.calls.user')" for="platform-calls-user">
          <UInput id="platform-calls-user" v-model="user" inputmode="numeric" class="w-full" :placeholder="t('platformCenterAudit.calls.userPlaceholder')" :disabled="!hydrated" @update:model-value="patchUser()" />
        </SharedFilterField>
        <template #active>
          <SharedFilterChip v-if="userId" :label="`${t('platformCenterAudit.calls.user')}: ${userId}`" @remove="patch({ user_id: undefined })" />
        </template>
      </SharedFilterBar>
    </template>
    <SharedDataTable
      bare
      :rows="items"
      :columns="columns"
      row-key="id"
      :loading="status === 'pending'"
      :error="error"
      :empty-text="t(userId ? 'platformCenterAudit.calls.noResults' : 'platformCenterAudit.calls.empty')"
      :caption="t('platformCenterAudit.tabs.calls')"
      @retry="refresh"
    >
      <template #when-cell="{ row: { original: call } }"><time :datetime="call.created_at">{{ at(call.created_at) }}</time></template>
      <template #user-cell="{ row: { original: call } }"><bdi class="tabular-nums">{{ call.actor_user_id }}</bdi></template>
      <template #capability-cell="{ row: { original: call } }">{{ capabilityLabel(call.capability) }}</template>
      <template #route-cell="{ row: { original: call } }"><bdi dir="ltr">{{ call.method }} {{ call.route }}</bdi></template>
      <template #target-cell="{ row: { original: call } }"><bdi class="break-all">{{ call.target ?? '—' }}</bdi></template>
      <template #result-cell="{ row: { original: call } }"><SharedStatusBadge :tone="CALL_RESULT_TONE[call.result]" :label="t(`platformCenterAudit.calls.results.${call.result}`)" /></template>
      <template #response-cell="{ row: { original: call } }"><bdi dir="ltr">{{ response(call) }}</bdi></template>
      <template #mobile-row="{ row: call }">
        <div class="flex flex-wrap items-start justify-between gap-2">
          <h2 class="font-medium">{{ capabilityLabel(call.capability) }}</h2>
          <SharedStatusBadge :tone="CALL_RESULT_TONE[call.result]" :label="t(`platformCenterAudit.calls.results.${call.result}`)" />
        </div>
        <p class="mt-2 text-sm"><bdi dir="ltr">{{ call.method }} {{ call.route }}</bdi> · <bdi dir="ltr">{{ response(call) }}</bdi></p>
        <p v-if="call.target" class="mt-1 text-xs text-muted">{{ t('platformCenterAudit.calls.target') }}: <bdi class="break-all">{{ call.target }}</bdi></p>
        <p class="mt-1 text-xs text-muted">{{ t('platformCenterAudit.calls.user') }}: <bdi>{{ call.actor_user_id }}</bdi> · <time :datetime="call.created_at">{{ at(call.created_at) }}</time></p>
      </template>
    </SharedDataTable>
    <template v-if="data && data.total" #footer>
      <SharedListFooter :count-label="t('platformCenter.common.total', { total: data.total })" :page="page" :pages="pages" :disabled="status === 'pending'" @update:page="value => patch({ page: value > 1 ? String(value) : undefined })" />
    </template>
  </SharedListCard>
</template>

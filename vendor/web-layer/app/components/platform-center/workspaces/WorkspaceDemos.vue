<script setup lang="ts">
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE, platformDemoListSchema } from '@liwan/commercial-contracts/platform/read'
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { usePlatformCenterApi, usePlatformCenterDemoAction } from '../../../composables/usePlatformCenterApi'
import { demoActionAvailable, demoLeadTo, demoRemainingMinutes, useDemoActions } from './demos'
import { DEMO_STATE_TONES } from './workspaces'

// The demo workspaces below the workspace list. Its pages have their own query key, so they never move the list above.
const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const { can } = useAccess()
const { me } = useMe()
const pageOf = (query: typeof route.query) => Math.min(listPageNumber(query.demoPage), PLATFORM_READ_MAX_PAGE)
const page = computed(() => pageOf(route.query))
// Only another demo page abandons the draft; the other queries of this screen keep it.
const sameDraft = (to: { query: typeof route.query }, from: { query: typeof route.query }) => pageOf(to.query) === pageOf(from.query)
const { data, error, status, refresh } = usePlatformCenterApi('/demos', platformDemoListSchema, { query: () => ({ page: page.value }) })
const items = computed(() => data.value?.items ?? [])
const pages = computed(() => Math.ceil((data.value?.total ?? 0) / PLATFORM_READ_PAGE_SIZE))
// Who may act, as one value: a confirmation never survives a change of person, company or permission. The server checks all of it again.
const actor = computed(() => {
  const who = me.value
  const allowed = can('platform_center.operations.manage') && who?.read_only === false && who.platform?.read_only === false
  return allowed ? `${who.id}:${who.company.id}` : null
})
const canManage = computed(() => actor.value !== null)
const canReadCrm = computed(() => can('crm.leads.read'))
const clock = ref(Date.now())
let timer: ReturnType<typeof setInterval> | undefined
onMounted(() => { timer = setInterval(() => { clock.value = Date.now() }, 60_000) })
onUnmounted(() => { clearInterval(timer) })
// The tick redraws the rows; a check between two ticks still reads the present time.
const now = () => Math.max(clock.value, Date.now())
const { selection, reason, confirmSlug, hours, busy, failureKey, outcome, canSubmit, open, close, submit } = useDemoActions({ items, page, actor, hydrated, send: usePlatformCenterDemoAction(), refresh, now })
function setPage(next: number) {
  if (hydrated.value && !busy.value) void router.replace({ query: { ...route.query, demoPage: next > 1 ? String(next) : undefined } })
}
</script>

<template>
  <SharedRecordSection variant="list" :title="t('platformCenterWorkspaces.demos.title')" data-testid="workspace-demos">
    <SharedUnsavedChanges :dirty="Boolean(selection && reason.trim())" guard-route-updates :same-draft="sameDraft" />
    <p v-if="data" class="px-(--liwan-card-pad) py-3 text-sm text-muted">
      {{ data.capacity.limit === null ? t('platformCenterWorkspaces.demos.disabled', { used: data.capacity.used }) : t('platformCenterWorkspaces.demos.capacity', { used: data.capacity.used, limit: data.capacity.limit }) }}
    </p>
    <UAlert v-if="failureKey" class="m-(--liwan-card-pad)" color="error" variant="subtle" role="alert" :title="t(failureKey)" />
    <p v-if="outcome" class="px-(--liwan-card-pad) py-3 text-sm text-highlighted" role="status">{{ t(`platformCenterWorkspaces.demos.outcomes.${outcome}`) }}</p>
    <SharedPageState :loading="(status === 'idle' || status === 'pending') && !data" :error="error" :empty="!items.length" :empty-text="t('platformCenterWorkspaces.demos.empty')" @retry="refresh">
      <ul class="divide-y divide-default">
        <li v-for="demo in items" :key="demo.slug" class="space-y-3 px-(--liwan-card-pad) py-3 text-sm">
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1">
            <bdi dir="ltr" class="font-medium text-highlighted">{{ demo.slug }}</bdi>
            <SharedStatusBadge :tone="DEMO_STATE_TONES[demo.state]" :label="t(`platformCenterWorkspaces.demos.state.${demo.state}`)" />
            <span class="text-muted">{{ t('platformCenterWorkspaces.demos.created', { time: formatLiwanDateTime(demo.created_at) }) }}</span>
            <span class="text-muted">{{ t('platformCenterWorkspaces.demos.expires', { time: formatLiwanDateTime(demo.expires_at) }) }}</span>
            <span v-if="demoRemainingMinutes(demo, clock) !== null" class="text-muted">{{ demoRemainingMinutes(demo, clock) === 0 ? t('platformCenterWorkspaces.demos.ended') : t('platformCenterWorkspaces.demos.remaining', { minutes: demoRemainingMinutes(demo, clock) }) }}</span>
            <span class="text-muted">{{ t('platformCenterWorkspaces.demos.extended', { count: demo.extended_count }) }}</span>
            <NuxtLink v-if="demoLeadTo(demo.lead_id, canReadCrm)" :to="demoLeadTo(demo.lead_id, canReadCrm)!" class="text-highlighted hover:underline">{{ t('platformCenterWorkspaces.demos.lead', { id: demo.lead_id }) }}</NuxtLink>
          </div>
          <div v-if="canManage" class="flex flex-wrap gap-2">
            <UButton v-if="demoActionAvailable(demo, 'extend', clock)" color="neutral" variant="outline" size="sm" :disabled="!hydrated || busy" @click="open(demo, 'extend')">{{ t('platformCenterWorkspaces.demos.extend') }}</UButton>
            <UButton v-if="demoActionAvailable(demo, 'drop', clock)" color="error" variant="ghost" size="sm" :disabled="!hydrated || busy" @click="open(demo, 'drop')">{{ t('platformCenterWorkspaces.demos.drop') }}</UButton>
            <UButton v-if="demoActionAvailable(demo, 'cooldown', clock)" color="neutral" variant="outline" size="sm" :disabled="!hydrated || busy" @click="open(demo, 'cooldown')">{{ t('platformCenterWorkspaces.demos.cooldown') }}</UButton>
          </div>
          <SharedInlineConfirm
            v-if="selection?.demo.slug === demo.slug"
            :color="selection.mode === 'drop' ? 'error' : 'primary'"
            :title="t(`platformCenterWorkspaces.demos.confirm.${selection.mode}`, { slug: selection.demo.slug })"
            :description="t(`platformCenterWorkspaces.demos.hints.${selection.mode}`)"
            :confirm-label="t(`platformCenterWorkspaces.demos.${selection.mode}`)"
            :pending="busy"
            :disabled="!canSubmit"
            @confirm="submit"
            @cancel="close"
          >
            <div class="mt-3 space-y-3">
              <UFormField v-if="selection.mode === 'extend'" :label="t('platformCenterWorkspaces.demos.hours')" required>
                <UInput v-model.number="hours" type="number" :min="1" :max="24" :step="1" :disabled="!hydrated || busy" />
              </UFormField>
              <UFormField v-else :label="t('platformCenterWorkspaces.demos.confirmSlug')" :help="selection.demo.slug" required>
                <UInput v-model="confirmSlug" dir="ltr" :disabled="!hydrated || busy" autocomplete="off" />
              </UFormField>
              <UFormField :label="t('platformCenterWorkspaces.demos.reason')" :help="t('platformCenterWorkspaces.withdraw.reasonHelp')" required>
                <UTextarea v-model="reason" :maxlength="1000" :disabled="!hydrated || busy" class="w-full" />
              </UFormField>
            </div>
          </SharedInlineConfirm>
        </li>
      </ul>
    </SharedPageState>
    <SharedPagination class="px-(--liwan-card-pad) py-3" :page="page" :pages="pages" :disabled="status === 'pending' || busy || !hydrated" @update:page="setPage" />
  </SharedRecordSection>
</template>

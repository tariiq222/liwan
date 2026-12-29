<script setup lang="ts">
import { vendorDemoDropInputSchema, type VendorDemo, type VendorDemoList } from '@liwan/commercial-contracts'
import { PLATFORM_READ_MAX_PAGE, PLATFORM_READ_PAGE_SIZE } from '@liwan/commercial-contracts/platform/read'
import { failureKey } from '@/composables/useStepUp'
import { formatBusinessDateTime } from '@/utils/vendorTime'

const { t } = useI18n()
const { can } = useVendorContext()
const { request } = useVendorApi()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const page = computed(() => {
  const value = Number(route.query.demos_page ?? 1)
  return Number.isInteger(value) && value >= 1 && value <= PLATFORM_READ_MAX_PAGE ? value : 1
})
const { data, error, pending, refresh } = useAsyncData(
  () => `vendor:demos:${page.value}`,
  () => can('vendor.operations.run') ? request<VendorDemoList>('demos', { query: { page: page.value } }) : Promise.resolve(null),
  { watch: [page] },
)
const pages = computed(() => Math.max(1, Math.ceil((data.value?.total ?? 0) / (data.value?.page_size ?? PLATFORM_READ_PAGE_SIZE))))
const target = ref<VendorDemo | null>(null)
const reason = ref('')
const confirmSlug = ref('')
const busy = ref(false)
const actionError = ref<unknown>(null)
const done = ref<string | null>(null)
const dirty = computed(() => Boolean(target.value && (reason.value.trim() || confirmSlug.value.trim())))
const actionErrorKey = computed(() => failureKey(actionError.value, 'vendor.demos.actionFailed'))
const canStop = computed(() => hydrated.value && can('vendor.operations.run') && !busy.value && target.value !== null
  && confirmSlug.value === target.value.slug && vendorDemoDropInputSchema.safeParse({ confirm_slug: confirmSlug.value, reason: reason.value }).success)
const live = (demo: VendorDemo) => demo.state === 'active' || demo.state === 'provisioning'

function openStop(demo: VendorDemo) {
  if (!hydrated.value || !can('vendor.operations.run') || busy.value || target.value || !live(demo)) return
  target.value = demo
  reason.value = ''
  confirmSlug.value = ''
  actionError.value = null
  done.value = null
}
function closeStop() { if (!busy.value) { target.value = null; reason.value = ''; confirmSlug.value = ''; actionError.value = null } }
function setPage(value: number) {
  if (!hydrated.value || busy.value || dirty.value || !Number.isInteger(value) || value < 1 || value > PLATFORM_READ_MAX_PAGE) return
  closeStop()
  void router.replace({ path: '/operations', query: { ...route.query, demos_page: value > 1 ? String(value) : undefined } })
}
async function stopDemo() {
  if (!canStop.value || !target.value) return
  const slug = target.value.slug
  const body = vendorDemoDropInputSchema.parse({ confirm_slug: confirmSlug.value, reason: reason.value })
  busy.value = true
  actionError.value = null
  try {
    const result = await request<{ outcome: 'dropped' | 'already_ended' }>(`demos/${slug}/drop`, { method: 'POST', body })
    target.value = null
    reason.value = ''
    confirmSlug.value = ''
    done.value = result.outcome === 'already_ended' ? 'vendor.demos.alreadyEnded' : 'vendor.demos.stopRequested'
    await refresh()
  } catch (cause) { actionError.value = cause }
  finally { busy.value = false }
}
</script>

<template>
  <SharedRecordSection v-if="can('vendor.operations.run')" variant="list" :title="t('vendor.demos.title')" :description="t('vendor.demos.hint')" data-testid="demo-operations-panel">
    <SharedUnsavedChanges :dirty="dirty" />
    <template #actions><UButton color="neutral" variant="outline" :disabled="!hydrated || busy || pending" @click="refresh()">{{ t('vendor.demos.refresh') }}</UButton></template>
    <div class="space-y-3 p-[var(--liwan-card-pad)]">
      <UAlert color="warning" variant="subtle" icon="i-lucide-triangle-alert" :title="t('vendor.demos.warning')" :description="t('vendor.demos.warningDetail')" />
      <p v-if="data" class="text-sm text-muted">{{ t('vendor.demos.capacity', { used: data.capacity.used, limit: data.capacity.limit ?? t('vendor.common.unknown') }) }}</p>
      <UAlert v-if="done" color="success" variant="subtle" role="status" :title="t(done)" />
      <UAlert v-if="actionError" color="error" variant="subtle" role="alert" :title="t(actionErrorKey)" />
    </div>
    <SharedPageState :loading="pending" :error="error" :empty="!data?.items.length" :empty-text="t('vendor.demos.empty')" @retry="refresh">
      <ul class="divide-y divide-default">
        <li v-for="demo in data?.items ?? []" :key="demo.slug" class="flex flex-wrap items-center justify-between gap-3 p-[var(--liwan-card-pad)]">
          <div class="min-w-0 space-y-1">
            <p class="font-medium"><bdi>{{ demo.slug }}</bdi></p>
            <p class="text-sm text-muted">{{ t(`vendor.demos.states.${demo.state}`) }} · {{ t('vendor.demos.expires') }}: {{ formatBusinessDateTime(demo.expires_at) }}</p>
            <p v-if="demo.cleanup !== 'not_requested'" class="text-sm" :class="demo.cleanup === 'retrying' ? 'text-warning' : 'text-muted'">{{ t(`vendor.demos.cleanup.${demo.cleanup}`) }}</p>
          </div>
          <UButton v-if="live(demo)" color="error" variant="outline" :disabled="!hydrated || busy || target !== null" :aria-label="t('vendor.demos.stopNamed', { slug: demo.slug })" @click="openStop(demo)">{{ t('vendor.demos.stop') }}</UButton>
        </li>
      </ul>
    </SharedPageState>
    <div v-if="target" class="p-[var(--liwan-card-pad)]">
      <SharedInlineConfirm :title="t('vendor.demos.confirmTitle', { slug: target.slug })" :description="t('vendor.demos.warningDetail')" :confirm-label="t('vendor.demos.stop')" :pending="busy" :disabled="!canStop" @cancel="closeStop" @confirm="stopDemo">
        <div class="mt-3 grid gap-3">
          <UFormField :label="t('vendor.demos.reason')" name="demo-stop-reason" required><UTextarea v-model="reason" :maxlength="1000" :disabled="busy || !hydrated" class="w-full" /></UFormField>
          <UFormField :label="t('vendor.demos.confirmSlug', { slug: target.slug })" name="demo-stop-slug" required><UInput v-model="confirmSlug" dir="ltr" autocomplete="off" :disabled="busy || !hydrated" class="w-full" /></UFormField>
        </div>
      </SharedInlineConfirm>
    </div>
    <div v-if="data" class="p-[var(--liwan-card-pad)]"><SharedListFooter :count-label="t('vendor.pagination.total', { count: data.total }, data.total)" :page="page" :pages="pages" :disabled="!hydrated || busy || pending || dirty" @update:page="setPage" /></div>
  </SharedRecordSection>
</template>

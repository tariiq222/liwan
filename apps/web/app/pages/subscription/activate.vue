<script setup lang="ts">
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { trialActivationReturnPath } from '@/utils/subscription'

definePageMeta({ layout: false, middleware: 'customer-commercial' })
const { t } = useI18n()
const api = useSubscriptionApi()
const router = useRouter()
const route = useRoute()
const { me, refresh } = useMe()
const { can } = useCustomerCapabilities()
const hydrated = useHydrated()
const checked = useTrialActivationChecked()
// The guard that sent a founder here records where they were going: every exit returns there instead of the home page.
// Only a page of this workspace is followed, so a crafted link cannot bounce the browser off it.
const deepLink = computed(() => trialActivationReturnPath(route.query.next))
// A workspace that just became ready follows the readiness rule the route guard applies too.
const readyDestination = useTrialReadyDestination()
const POLL_LIMIT_MS = 5 * 60 * 1000
let deadline = 0
const busy = ref(false)
const failed = ref(false)
// The clock already started but the apps are not open yet: the server retries on its own, so the page keeps asking.
const delayedEnd = ref<string | null>(null)
const activationState = ref<'waiting' | 'applying' | 'failed' | 'ready'>('waiting')
let retryTimer: ReturnType<typeof setTimeout> | undefined
let disposed = false

const progressValue = computed(() => (activationState.value === 'applying' ? 70 : activationState.value === 'ready' ? 100 : 40))
const steps = computed(() => [
  { id: 'session', status: 'done' as const },
  { id: 'apps', status: activationState.value === 'ready' ? 'done' as const : 'now' as const },
  { id: 'workspace', status: activationState.value === 'ready' ? 'done' as const : 'wait' as const },
])

async function openTrial(start: boolean) {
  if (busy.value || disposed) return
  if (!can('subscription.manage')) { await router.replace('/'); return }
  if (start && (!deadline || failed.value)) deadline = Date.now() + POLL_LIMIT_MS
  if (!delayedEnd.value && Date.now() >= deadline) { failed.value = true; return }
  busy.value = true
  failed.value = false
  try {
    const status = await (start ? api.activateTrial() : api.trialActivation())
    if (disposed) return
    if (status.state === 'failed') {
      activationState.value = 'failed'
      delayedEnd.value = status.trial_ends_at ?? null
      retryTimer = setTimeout(() => { void openTrial(false) }, 3000)
    } else if (status.state === 'waiting' || status.state === 'applying') {
      activationState.value = status.state
      retryTimer = setTimeout(() => { void openTrial(status.state === 'waiting') }, 3000)
    } else {
      activationState.value = 'ready'
      delayedEnd.value = null
      await refresh()
      if (disposed) return
      const identity = me.value
      if (identity) checked.value = identity.id
      // The guard sends the founder here only while the trial is pending, applying or failed, so this redirect cannot loop.
      const target = status.state === 'ready' && identity ? await readyDestination(identity, route.query.next) : deepLink.value
      // The destination read is awaited: leave only if the page is still open and the same user is still signed in.
      if (disposed || (identity && me.value?.id !== identity.id)) return
      await router.replace(target)
      if (disposed) return
    }
  } catch {
    if (disposed) return
    if (delayedEnd.value) retryTimer = setTimeout(() => { void openTrial(false) }, 3000)
    else failed.value = true
  } finally {
    busy.value = false
  }
}

async function continueWithoutTrial() {
  if (me.value) checked.value = me.value.id
  await router.replace(deepLink.value)
}

onMounted(() => { void openTrial(true) })
onBeforeUnmount(() => { disposed = true; clearTimeout(retryTimer) })
</script>

<template>
  <SharedStandalonePage
    variant="split"
    :headline="t('subscription.activation.brandHeadline')"
    :lead="t('subscription.activation.brandLead')"
    :title="t('subscription.activation.title')"
    :subtitle="!failed && !delayedEnd ? t('subscription.activation.wait') : undefined"
  >
    <template #topbar-end><AuthLocaleToggle /></template>

    <div v-if="delayedEnd" class="grid gap-4">
      <UAlert role="status" color="warning" variant="subtle" :title="t('subscription.activation.delayed', { date: formatDateTime(delayedEnd, 'Asia/Riyadh') })" />
      <UButton type="button" size="xl" block variant="outline" color="neutral" :disabled="!hydrated" :label="t('subscription.activation.continue')" @click="continueWithoutTrial" />
    </div>
    <div v-else-if="!failed" role="status" class="grid gap-5" data-testid="subscription-activation-progress">
      <SharedProgress :value="progressValue" size="md" :label="t('subscription.activation.title')" />
      <ol class="grid divide-y divide-default">
        <li
          v-for="(item, idx) in steps"
          :key="item.id"
          class="flex items-center gap-3.5 py-3"
          :data-status="item.status"
          :aria-current="item.status === 'now' ? 'step' : undefined"
        >
          <span
            class="grid size-7 shrink-0 place-items-center rounded-full text-sm"
            :class="{
              'bg-success text-white': item.status === 'done',
              'border-2 border-primary border-t-transparent motion-safe:animate-spin': item.status === 'now',
              'border-2 border-default text-muted': item.status === 'wait',
            }"
          >
            <UIcon v-if="item.status === 'done'" name="i-lucide-check" class="size-4" aria-hidden="true" />
            <template v-else-if="item.status === 'wait'">{{ idx + 1 }}</template>
          </span>
          <span :class="item.status === 'wait' ? 'text-sm text-muted' : 'text-sm font-medium text-highlighted'">
            {{ t(`subscription.activation.steps.${item.id}`) }}
          </span>
        </li>
      </ol>
    </div>
    <div v-else class="grid gap-3">
      <UAlert role="alert" color="error" variant="subtle" :title="t('subscription.activation.failed')" />
      <UButton type="button" size="xl" block :loading="busy" :disabled="!hydrated || busy" :label="t('subscription.activation.retry')" @click="openTrial(true)" />
      <UButton type="button" size="xl" block variant="outline" color="neutral" :disabled="!hydrated" :label="t('subscription.activation.continue')" @click="continueWithoutTrial" />
    </div>
  </SharedStandalonePage>
</template>

<script setup lang="ts">
import { HelpdeskRequestSchema, type RequestTypeCode } from '@liwan/contracts'
import { matchedRouteKey } from 'vue-router'
import { useHelpdeskRequest } from '@/composables/useHelpdeskRequest'
import { useCustomerCapabilities } from '@/composables/useSubscription'
import FeedbackReceipt from '@/components/account/FeedbackReceipt.vue'

// A request to the Liwan team from the place that raises it (a locked application, the subscription page): one button
// that opens the form in place. It offers only the kinds the server would accept from this account, and nothing in a
// demo or where there is no desk to send to (`non_saas` included). The subject is written for the user.
type TeamRequestKind = Extract<RequestTypeCode, 'app_trial' | 'subscription_change' | 'subscription_cancel'>

const props = defineProps<{
  /** The request kinds this place offers. */
  kinds: readonly TeamRequestKind[]
  /** The application's localized name. */
  application?: string
}>()

const APPLICATION_MAX = 64
const BODY_MAX = 5000

const { t } = useI18n()
const route = useRoute()
const router = useRouter()
const hydrated = useHydrated()
const { me } = useMe()
const { can } = useCustomerCapabilities()
const request = useHelpdeskRequest()
// The error page renders outside RouterView, where `SharedUnsavedChanges` cannot register a leave guard; the draft is
// protected here instead.
const guardable = Boolean(inject(matchedRouteKey, null)?.value)

const eligible = computed(() => {
  const user = me.value
  if (!user || user.platform?.is_demo || !request.configured.value) return []
  // The server's own rule (`assertMayRequest`): a trial for an account that takes writes, a plan change for its manager.
  return props.kinds.filter(value => value === 'app_trial' ? !user.read_only : can('subscription.manage'))
})

const open = ref(false)
const picked = ref<TeamRequestKind>()
const body = ref('')
const kind = computed({
  get: () => eligible.value.find(value => value === picked.value) ?? eligible.value[0],
  set: (value) => { picked.value = value },
})
const kindItems = computed(() => eligible.value.map(value => ({ value, label: t(`helpdeskRequest.entry.subject.${value}`) })))
// A trial with no application named must say in the details which one it is about.
const optional = computed(() => kind.value === 'app_trial' && Boolean(props.application))

const bodyError = computed(() => {
  if (!body.value.trim()) return optional.value ? undefined : t('account.feedback.bodyRequired')
  return HelpdeskRequestSchema.shape.body.safeParse(body.value).success ? undefined : t('account.feedback.bodyInvalid')
})
const counter = computed(() => `\u2066${t('account.feedback.counter', { used: [...body.value].length, max: BODY_MAX })}\u2069`)

// With nothing left to offer the form is gone, and its draft guards nothing.
const dirty = computed(() => Boolean(kind.value) && !request.answer.value && Boolean(body.value.trim()))
const heldPath = ref<string | null>(null)
let leaving = false
watch(dirty, (value) => { if (!value) heldPath.value = null })

function warnBeforeUnload(event: BeforeUnloadEvent) {
  if (!dirty.value) return
  event.preventDefault()
  event.returnValue = ''
}

if (!guardable) {
  let removeGuard: (() => void) | undefined
  onMounted(() => {
    window.addEventListener('beforeunload', warnBeforeUnload)
    removeGuard = router.beforeEach((to) => {
      // Signing out and an expired session are never held.
      if (!dirty.value || leaving || to.path === '/login') return true
      heldPath.value = to.fullPath
      return false
    })
  })
  onBeforeUnmount(() => {
    window.removeEventListener('beforeunload', warnBeforeUnload)
    removeGuard?.()
  })
}

async function leave() {
  const destination = heldPath.value
  if (!destination) return
  heldPath.value = null
  leaving = true
  try { await router.push(destination) } finally { leaving = false }
}

const busy = computed(() => !hydrated.value || request.pending.value)
const canSend = computed(() => !busy.value && !bodyError.value)

async function send() {
  const type = kind.value
  if (!type || !canSend.value) return
  const application = [...(props.application ?? '')].slice(0, APPLICATION_MAX).join('').trim()
  await request.submit({
    type,
    subject: [t(`helpdeskRequest.entry.subject.${type}`), application].filter(Boolean).join(': '),
    body: body.value.trim() || t('helpdeskRequest.entry.defaultBody'),
    application: application || undefined,
    page: route.path,
  })
}

function close() {
  request.reset()
  picked.value = undefined
  body.value = ''
  open.value = false
}
</script>

<template>
  <div v-if="kind" :class="{ 'w-full text-start': open }" data-testid="team-request">
    <UButton v-if="!open" type="button" color="neutral" variant="outline" icon="i-lucide-send" :disabled="!hydrated" :label="t(`helpdeskRequest.entry.open.${kind}`)" data-testid="team-request-open" @click="open = true" />
    <FeedbackReceipt v-else-if="request.answer.value" :answer="request.answer.value" @again="close" />
    <form v-else class="liwan-form" novalidate data-testid="team-request-form" @submit.prevent="send">
      <SharedUnsavedChanges v-if="guardable" :dirty="dirty" />
      <SharedInlineConfirm v-if="heldPath" color="warning" :title="t('app.unsavedChangesTitle')" :description="t('app.unsavedChanges')" :confirm-label="t('app.discardAndLeave')" :cancel-label="t('app.stay')" @confirm="leave" @cancel="heldPath = null" />
      <UAlert v-if="request.errorMessage.value" role="alert" color="error" variant="subtle" :title="request.errorMessage.value" data-testid="team-request-error" />
      <SharedFormSection panel :description="t('helpdeskRequest.entry.notice')">
        <div class="grid gap-4">
          <SharedFormField v-if="eligible.length > 1" :label="t('account.feedback.type')" name="team-request-kind">
            <SharedSegmentedControl v-model="kind" :items="kindItems" :label="t('account.feedback.type')" :disabled="busy" data-testid="team-request-kind" />
          </SharedFormField>
          <SharedFormField :label="t('account.feedback.body')" name="team-request-body" :required="!optional" :help="optional ? t('helpdeskRequest.entry.optional') : undefined" :error="bodyError">
            <UTextarea v-model="body" class="w-full" :rows="4" :maxlength="BODY_MAX" :disabled="busy" data-testid="team-request-body" />
            <p class="mt-1 text-end text-xs text-muted">{{ counter }}</p>
          </SharedFormField>
        </div>
      </SharedFormSection>
      <SharedFormActions>
        <div class="ms-auto flex flex-wrap items-center gap-2">
          <UButton type="button" color="neutral" variant="outline" :disabled="busy" :label="t('app.cancel')" data-testid="team-request-cancel" @click="close" />
          <UButton type="submit" :disabled="!canSend" :loading="request.pending.value" :label="t('account.feedback.submit')" data-testid="team-request-submit" />
        </div>
      </SharedFormActions>
    </form>
  </div>
</template>

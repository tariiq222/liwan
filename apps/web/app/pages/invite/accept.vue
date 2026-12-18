<script setup lang="ts">
import { MIN_PASSWORD_LENGTH } from '@liwan/contracts'
import { formatDateTime } from '@liwan/ui/app/utils/formatDate'
import { displayNameFromEmail, mergeQuickSetupDraft } from '@/components/auth/quickSetup'
import type { SignupSetupDraft } from '@/utils/subscription'

definePageMeta({ layout: false, access: 'public', middleware: 'customer-commercial' })

const TOKEN_STORAGE_KEY = 'liwan:invite:token'
const POLL_LIMIT_MS = 5 * 60 * 1000

const { t } = useI18n()
const { branding } = useBranding()
const requestUrl = useRequestURL()
const router = useRouter()
const { me, refresh } = useMe()
const { can } = useCustomerCapabilities()
const subscriptionApi = useSubscriptionApi()
const trialChecked = useTrialActivationChecked()
const { $api } = useApi()

const token = ref('')
const password = ref('')
const confirm = ref('')
const passwordTouched = ref(false)
const confirmTouched = ref(false)
const submitted = ref(false)
const pending = ref(false)
// Start in 'checking' on both SSR and client so there is no hydration mismatch or 'invalid' flash before mount reads the hash.
const state = ref<'checking' | 'form' | 'finalizing' | 'invalid' | 'accountUnavailable' | 'success'>('checking')
// A valid token whose password was refused, whose acceptance is still running or whose service is
// unavailable keeps the form; the last two keep the typed password so the same button retries.
const formError = ref<'passwordRejected' | 'inProgress' | 'unavailable' | null>(null)
const login = ref<string | null>(null)
const inviteMode = ref<'founder' | 'member' | null>(null)
const hasSetupDraft = ref(false)
const showQuickSetup = ref(false)
const quickSetupDraft = ref<SignupSetupDraft>({})
const serverSetupDraft = ref<SignupSetupDraft | null>(null)
const finalizingStage = ref<'trial' | 'setup' | 'done'>('trial')
const activationBusy = ref(false)
const activationFailed = ref(false)
const delayedEnd = ref<string | null>(null)
const hydrated = useHydrated()

let deadline = 0
let retryTimer: ReturnType<typeof setTimeout> | undefined
let disposed = false

const isFounder = computed(() => inviteMode.value === 'founder')
const requestHost = computed(() => requestUrl.host || requestUrl.hostname)
const pageTitle = computed(() => {
  if (state.value === 'finalizing') return t('invite.finalizing.title')
  return isFounder.value ? t('invite.founderTitle') : t('invite.title')
})
const pageSubtitle = computed(() => {
  if (state.value === 'finalizing') return activationFailed.value ? undefined : t('invite.finalizing.subtitle')
  if (state.value !== 'form') return undefined
  return isFounder.value ? t('invite.founderSubtitle') : t('invite.subtitle')
})
const brandHeadline = computed(() => (isFounder.value ? t('invite.founderBrandHeadline') : (branding.value?.name ?? t('auth.brandHeadline'))))
const brandLead = computed(() => (isFounder.value ? t('invite.founderBrandLead') : t('invite.memberBrandLead')))

const finalizingSteps = computed(() => [
  { id: 'password', status: 'done' as const },
  { id: 'session', status: 'done' as const },
  { id: 'trial', status: finalizingStage.value === 'trial' ? 'now' as const : 'done' as const },
  { id: 'dashboard', status: finalizingStage.value === 'setup' ? 'now' as const : finalizingStage.value === 'done' ? 'done' as const : 'wait' as const },
])
const finalizingPercent = computed(() => (finalizingStage.value === 'trial' ? 65 : finalizingStage.value === 'setup' ? 88 : 100))

useHead(() => ({ title: `${pageTitle.value} — ${branding.value?.name ?? t('app.productName')}` }))

const lengthOk = computed(() => password.value.trim().length >= MIN_PASSWORD_LENGTH)
const matchOk = computed(() => !!confirm.value && password.value === confirm.value)
// Each rule shows an icon and a state text for assistive technology, never colour alone.
const passwordRules = computed(() => [
  { label: t('invite.ruleLength'), met: lengthOk.value },
  { label: t('invite.ruleMatch'), met: matchOk.value },
])
const passwordError = computed(() => ((submitted.value || passwordTouched.value) && !lengthOk.value ? t('invite.ruleLength') : undefined))
const confirmError = computed(() => ((submitted.value || confirmTouched.value) && !matchOk.value ? t('invite.ruleMatch') : undefined))
const loginHref = computed(() => (login.value ? { path: '/login', query: { login: login.value } } : '/login'))

function readStoredToken(): string {
  try { return sessionStorage.getItem(TOKEN_STORAGE_KEY) ?? '' } catch { return '' }
}

function storeToken(value: string) {
  try { sessionStorage.setItem(TOKEN_STORAGE_KEY, value) } catch { /* ignore private storage refusal */ }
}

function clearStoredToken() {
  try { sessionStorage.removeItem(TOKEN_STORAGE_KEY) } catch { /* ignore */ }
}

async function applyOnboardingDraft() {
  try {
    await $api('/api/v1/setup/progress', { method: 'PUT', body: { step: 'apps', outcome: 'done' } })
  } catch { /* best-effort */ }

  const merged = mergeQuickSetupDraft(serverSetupDraft.value, quickSetupDraft.value)
  const companyBody: Record<string, string | boolean> = {}
  if (merged.company_registry) companyBody.company_registry = merged.company_registry
  if (merged.vat) {
    companyBody.vat = merged.vat
    companyBody.vat_registered = true
  }
  if (merged.city) companyBody.city = merged.city
  if (merged.website) companyBody.website = merged.website
  if (Object.keys(companyBody).length > 0) {
    try {
      await $api('/api/v1/admin/company', { method: 'PATCH', body: companyBody })
      await $api('/api/v1/setup/progress', { method: 'PUT', body: { step: 'company', outcome: 'done' } })
    } catch { /* best-effort */ }
  }

  const selfLogin = me.value?.login?.trim().toLowerCase()
  const invitees = (merged.team_emails ?? []).filter(email => email !== selfLogin)
  const companyId = me.value?.company?.id
  if (invitees.length > 0 && companyId) {
    try {
      const roles = await $api<{ items?: Array<{ id: number; assignable?: boolean; protected?: boolean }> }>('/api/v1/admin/roles', {
        query: { status: 'active', limit: 50 },
      })
      const items = roles?.items ?? []
      const defaultRole = items.find(role => role.assignable && !role.protected) ?? items.find(role => role.assignable) ?? items[0]
      if (defaultRole) {
        let invited = 0
        for (const email of invitees) {
          try {
            await $api('/api/v1/admin/users', {
              method: 'POST',
              body: {
                name: displayNameFromEmail(email),
                login: email,
                assignments: [{ role_id: defaultRole.id, scope: { kind: 'company', id: companyId } }],
              },
            })
            invited += 1
          } catch { /* best-effort per email */ }
        }
        if (invited >= 1) {
          try {
            await $api('/api/v1/setup/progress', { method: 'PUT', body: { step: 'team', outcome: 'done' } })
          } catch { /* best-effort */ }
        }
      }
    } catch { /* best-effort */ }
  }
}

async function finishAndEnterWorkspace() {
  if (disposed) return
  await refresh()
  if (disposed) return
  if (me.value) trialChecked.value = me.value.id
  finalizingStage.value = 'setup'
  await applyOnboardingDraft()
  if (disposed) return
  finalizingStage.value = 'done'
  await router.replace('/')
}

async function runTrialActivation(start: boolean) {
  if (activationBusy.value || disposed) return
  if (!can('subscription.manage')) {
    await finishAndEnterWorkspace()
    return
  }
  if (start && (!deadline || activationFailed.value)) deadline = Date.now() + POLL_LIMIT_MS
  if (!delayedEnd.value && Date.now() >= deadline) { activationFailed.value = true; return }
  activationBusy.value = true
  activationFailed.value = false
  try {
    const status = await (start ? subscriptionApi.activateTrial() : subscriptionApi.trialActivation())
    if (disposed) return
    if (status.state === 'failed') {
      delayedEnd.value = status.trial_ends_at ?? null
      retryTimer = setTimeout(() => { void runTrialActivation(false) }, 3000)
    } else if (status.state === 'waiting' || status.state === 'applying') {
      retryTimer = setTimeout(() => { void runTrialActivation(status.state === 'waiting') }, 3000)
    } else {
      delayedEnd.value = null
      await finishAndEnterWorkspace()
    }
  } catch {
    if (disposed) return
    if (delayedEnd.value) retryTimer = setTimeout(() => { void runTrialActivation(false) }, 3000)
    else activationFailed.value = true
  } finally {
    activationBusy.value = false
  }
}

async function continueToWorkspace() {
  clearTimeout(retryTimer)
  if (me.value) trialChecked.value = me.value.id
  finalizingStage.value = 'setup'
  await applyOnboardingDraft()
  if (!disposed) await router.replace('/')
}

// The link carries its token after '#', which never leaves the browser: read it on mount (falling back to sessionStorage
// after a reload that already stripped the hash), store it for reload resilience, strip the hash from the address bar,
// then ask whether the link is still usable. If the check itself fails, show the form anyway: accept still validates it.
onMounted(async () => {
  const match = /(?:^#|&)token=([^&]+)/.exec(window.location.hash)
  let resolved = ''
  if (match) {
    try { resolved = decodeURIComponent(match[1]!) } catch { resolved = '' }
    if (resolved) storeToken(resolved)
  } else {
    resolved = readStoredToken()
  }
  if (window.location.hash) history.replaceState(null, '', window.location.pathname + window.location.search)
  token.value = resolved
  if (!token.value) {
    clearStoredToken()
    state.value = 'invalid'
    return
  }
  try {
    const res = await $fetch<{ usable: boolean; mode?: 'founder' | 'member'; has_setup_draft?: boolean }>('/api/invitations/check', { method: 'POST', body: { token: token.value } })
    if (res?.usable === true) {
      inviteMode.value = res.mode === 'founder' ? 'founder' : 'member'
      hasSetupDraft.value = res.has_setup_draft === true
      state.value = 'form'
    } else {
      clearStoredToken()
      state.value = 'invalid'
    }
  } catch {
    state.value = 'form'
  }
})

onBeforeUnmount(() => {
  disposed = true
  clearTimeout(retryTimer)
})

async function submit() {
  submitted.value = true
  if (!hydrated.value || pending.value || !lengthOk.value || !matchOk.value) return
  pending.value = true
  formError.value = null
  let keepPassword = false
  try {
    const res = await $fetch<{ login: string | null; signed_in?: boolean; setup_draft?: SignupSetupDraft | null }>('/api/invitations/accept', { method: 'POST', body: { token: token.value, password: password.value } })
    login.value = res?.login ?? null
    clearStoredToken()
    if (res?.signed_in === true) {
      serverSetupDraft.value = res.setup_draft ?? null
      state.value = 'finalizing'
      finalizingStage.value = 'trial'
      await refresh()
      if (!disposed) await runTrialActivation(true)
    } else {
      state.value = 'success'
    }
  } catch (e: any) {
    const code = e?.data?.data?.code ?? e?.data?.code
    const status = Number(e?.statusCode ?? e?.status ?? e?.response?.status ?? 0)
    if (code === 'password_rejected') formError.value = 'passwordRejected'
    else if (code === 'in_progress') { formError.value = 'inProgress'; keepPassword = true }
    else if (code === 'account_unavailable') { clearStoredToken(); state.value = 'accountUnavailable' }
    else if (!Number.isFinite(status) || status === 0 || status === 429 || status >= 500) { formError.value = 'unavailable'; keepPassword = true }
    else { clearStoredToken(); state.value = 'invalid' }
  } finally {
    if (!keepPassword) {
      password.value = ''
      confirm.value = ''
      passwordTouched.value = false
      confirmTouched.value = false
      submitted.value = false
    }
    pending.value = false
  }
}
</script>

<template>
  <SharedStandalonePage
    variant="split"
    :headline="brandHeadline"
    :lead="brandLead"
    :title="pageTitle"
    :subtitle="pageSubtitle"
    :step="isFounder ? 4 : undefined"
    :steps="isFounder ? 4 : undefined"
    :step-label="isFounder ? t('signup.steps.label', { step: 4, total: 4 }) : undefined"
  >
    <template v-if="isFounder" #brand-extra>
      <section class="grid max-w-md gap-2 rounded-card bg-white/6 p-5 text-start ring ring-white/12" data-testid="invite-workspace-summary">
        <p class="text-xs font-medium text-white/70">{{ t('invite.workspaceLabel') }}</p>
        <p v-if="branding?.name" class="text-base font-semibold text-white">{{ branding.name }}</p>
        <p v-if="requestHost" class="text-sm text-white/90">
          <bdi dir="ltr">{{ requestHost }}</bdi>
        </p>
      </section>
    </template>
    <template v-if="branding?.logo_url" #topbar-start>
      <img :src="branding.logo_url" :alt="branding.name ?? t('app.productName')" class="h-8 w-auto max-w-40 object-contain">
    </template>
    <template #topbar-end><AuthLocaleToggle /></template>

    <div v-if="state === 'checking'" role="status" class="flex flex-col items-center justify-center gap-3 py-2 text-center text-sm text-muted">
      <SharedSaduLoader />
      <span>{{ t('invite.checking') }}</span>
    </div>

    <form v-else-if="state === 'form'" class="liwan-form" novalidate @submit.prevent="submit">
      <UFormField :label="t('invite.password')" name="password" :error="passwordError" required>
        <AuthPasswordInput
          id="password"
          v-model="password"
          autocomplete="new-password"
          maxlength="256"
          autofocus
          required
          :disabled="!hydrated || pending"
          @blur="passwordTouched = true"
        />
      </UFormField>
      <UFormField :label="t('invite.confirm')" name="confirm" :error="confirmError" required>
        <AuthPasswordInput
          id="confirm"
          v-model="confirm"
          autocomplete="new-password"
          maxlength="256"
          required
          :disabled="!hydrated || pending"
          @blur="confirmTouched = true"
        />
      </UFormField>
      <div class="text-sm text-muted">
        <p class="font-medium">{{ t('invite.rulesTitle') }}</p>
        <ul class="mt-1 grid gap-1">
          <li v-for="rule in passwordRules" :key="rule.label" class="flex items-center gap-2" :class="rule.met ? 'text-success' : ''">
            <UIcon :name="rule.met ? 'i-lucide-check' : 'i-lucide-x'" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ rule.label }}</span>
            <span class="sr-only">{{ rule.met ? t('invite.ruleMet') : t('invite.ruleUnmet') }}</span>
          </li>
        </ul>
      </div>

      <div v-if="isFounder" class="grid gap-3 border-t border-default pt-3" data-testid="invite-quick-setup-section">
        <div class="flex flex-wrap items-center justify-between gap-2">
          <span v-if="hasSetupDraft" class="inline-flex items-center gap-1.5 rounded-inner bg-success/10 px-2.5 py-1 text-xs font-medium text-success" data-testid="invite-quick-setup-saved">
            <UIcon name="i-lucide-circle-check" class="size-3.5 shrink-0" aria-hidden="true" />
            <span>{{ t('invite.quickSetupSaved') }}</span>
          </span>
          <UButton
            type="button"
            color="neutral"
            variant="link"
            size="sm"
            class="px-0"
            :disabled="!hydrated || pending"
            :label="hasSetupDraft ? t('invite.quickSetupEditToggle') : t('invite.quickSetupAddToggle')"
            data-testid="invite-quick-setup-toggle"
            @click="showQuickSetup = !showQuickSetup"
          />
        </div>
        <AuthSignupQuickSetupCard
          v-if="showQuickSetup"
          v-model="quickSetupDraft"
          :disabled="pending"
        />
      </div>

      <UAlert v-if="formError" role="alert" :color="formError === 'unavailable' ? 'warning' : 'error'" variant="subtle" :icon="formError === 'unavailable' ? 'i-lucide-cloud-off' : 'i-lucide-circle-alert'" :title="t(`invite.${formError}Title`)" :description="t(`invite.${formError}Body`)" />
      <UButton
        type="submit"
        size="xl"
        class="w-full justify-center"
        :disabled="!hydrated || pending"
        :loading="pending"
        :label="formError === 'unavailable' ? t('invite.retry') : (isFounder ? t('invite.founderSubmit') : t('invite.submit'))"
      />
    </form>

    <div v-else-if="state === 'finalizing'" class="grid gap-5" data-testid="invite-finalizing">
      <div class="grid gap-2">
        <SharedProgress :value="finalizingPercent" size="md" :label="t('invite.finalizing.progressLabel')" />
      </div>
      <ol class="grid divide-y divide-default">
        <li
          v-for="(item, idx) in finalizingSteps"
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
            {{ t(`invite.finalizing.steps.${item.id}`) }}
          </span>
        </li>
      </ol>

      <div v-if="delayedEnd" class="grid gap-3">
        <UAlert role="status" color="warning" variant="subtle" :title="t('subscription.activation.delayed', { date: formatDateTime(delayedEnd, 'Asia/Riyadh') })" />
        <UButton type="button" size="xl" block variant="outline" color="neutral" :disabled="!hydrated" :label="t('subscription.activation.continue')" @click="continueToWorkspace" />
      </div>
      <div v-else-if="activationFailed" class="grid gap-3">
        <UAlert role="alert" color="error" variant="subtle" :title="t('subscription.activation.failed')" />
        <UButton type="button" size="xl" block :loading="activationBusy" :disabled="!hydrated || activationBusy" :label="t('subscription.activation.retry')" @click="runTrialActivation(true)" />
        <UButton type="button" size="xl" block variant="outline" color="neutral" :disabled="!hydrated" :label="t('subscription.activation.continue')" @click="continueToWorkspace" />
      </div>
    </div>

    <div v-else-if="state === 'invalid'" class="grid gap-4">
      <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-circle-alert" :title="t('invite.invalidTitle')" :description="t('invite.invalidBody')" />
      <p class="text-center text-sm text-muted">{{ t('invite.alreadyActive') }}</p>
      <div class="grid gap-1">
        <UButton to="/login" color="neutral" variant="outline" size="xl" class="w-full justify-center" :label="t('invite.signIn')" />
        <UButton to="/forgot-password" color="neutral" variant="link" class="justify-center" :label="t('invite.forgotPassword')" />
      </div>
    </div>

    <div v-else-if="state === 'accountUnavailable'" class="grid gap-4">
      <UAlert role="alert" color="error" variant="subtle" icon="i-lucide-user-x" :title="t('invite.accountUnavailableTitle')" :description="t('invite.accountUnavailableBody')" />
      <div class="grid gap-1">
        <UButton to="/login" color="neutral" variant="outline" size="xl" class="w-full justify-center" :label="t('invite.signIn')" />
        <UButton to="/forgot-password" color="neutral" variant="link" class="justify-center" :label="t('invite.forgotPassword')" />
      </div>
    </div>

    <div v-else class="grid gap-4">
      <UAlert role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('invite.successTitle')">
        <template #description>
          <p>{{ t('invite.successBody') }}</p>
          <p v-if="login" class="mt-1 font-medium text-highlighted">
            <i18n-t keypath="invite.successLogin" tag="span">
              <template #login><bdi dir="ltr">{{ login }}</bdi></template>
            </i18n-t>
          </p>
        </template>
      </UAlert>
      <UButton :to="loginHref" size="xl" class="w-full justify-center" :label="t('invite.signIn')" />
    </div>
  </SharedStandalonePage>
</template>

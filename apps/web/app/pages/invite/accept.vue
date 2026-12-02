<script setup lang="ts">
import { MIN_PASSWORD_LENGTH } from '@liwan/contracts'

definePageMeta({ layout: false, access: 'public', middleware: 'customer-commercial' })

const TOKEN_STORAGE_KEY = 'liwan:invite:token'

const { t } = useI18n()
const { branding } = useBranding()
const token = ref('')
const password = ref('')
const confirm = ref('')
const passwordTouched = ref(false)
const confirmTouched = ref(false)
const submitted = ref(false)
const pending = ref(false)
// Start in 'checking' on both SSR and client so there is no hydration mismatch or 'invalid' flash before mount reads the hash.
const state = ref<'checking' | 'form' | 'invalid' | 'accountUnavailable' | 'success'>('checking')
// A valid token whose password was refused, whose acceptance is still running or whose service is
// unavailable keeps the form; the last two keep the typed password so the same button retries.
const formError = ref<'passwordRejected' | 'inProgress' | 'unavailable' | null>(null)
const login = ref<string | null>(null)
const hydrated = useHydrated()

useHead(() => ({ title: `${t('invite.title')} — ${branding.value?.name ?? t('app.productName')}` }))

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
    const res = await $fetch<{ usable: boolean }>('/api/invitations/check', { method: 'POST', body: { token: token.value } })
    if (res?.usable === true) {
      state.value = 'form'
    } else {
      clearStoredToken()
      state.value = 'invalid'
    }
  } catch {
    state.value = 'form'
  }
})

async function submit() {
  submitted.value = true
  if (!hydrated.value || pending.value || !lengthOk.value || !matchOk.value) return
  pending.value = true
  formError.value = null
  let keepPassword = false
  try {
    const res = await $fetch<{ login: string | null }>('/api/invitations/accept', { method: 'POST', body: { token: token.value, password: password.value } })
    login.value = res?.login ?? null
    clearStoredToken()
    state.value = 'success'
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
  <SharedStandalonePage>
    <template #header>
      <div class="flex flex-col items-center gap-2 text-center">
        <div class="flex w-full items-center justify-between gap-2">
          <img v-if="branding?.logo_url" :src="branding.logo_url" :alt="branding.name ?? t('app.productName')" class="h-8 w-auto max-w-40 object-contain">
          <SharedBrandWordmark v-else size="md" />
          <AuthLocaleToggle />
        </div>
        <p v-if="branding?.name" class="text-sm text-muted">{{ branding.name }}</p>
        <h1 class="font-display text-2xl font-bold text-highlighted">{{ t('invite.title') }}</h1>
      </div>
    </template>

    <div v-if="state === 'checking'" role="status" class="flex flex-col items-center justify-center gap-3 py-2 text-center text-sm text-muted">
      <SharedSaduLoader />
      <span>{{ t('invite.checking') }}</span>
    </div>

    <form v-else-if="state === 'form'" class="liwan-form" novalidate @submit.prevent="submit">
      <p class="-mt-2 text-center text-sm text-muted">{{ t('invite.subtitle') }}</p>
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
      <UAlert v-if="formError" role="alert" :color="formError === 'unavailable' ? 'warning' : 'error'" variant="subtle" :icon="formError === 'unavailable' ? 'i-lucide-cloud-off' : 'i-lucide-circle-alert'" :title="t(`invite.${formError}Title`)" :description="t(`invite.${formError}Body`)" />
      <UButton type="submit" size="lg" class="w-full justify-center" :disabled="!hydrated || pending" :loading="pending" :label="formError === 'unavailable' ? t('invite.retry') : t('invite.submit')" />
    </form>

    <div v-else-if="state === 'invalid'" class="grid gap-4">
      <UAlert role="alert" color="warning" variant="subtle" icon="i-lucide-circle-alert" :title="t('invite.invalidTitle')" :description="t('invite.invalidBody')" />
      <p class="text-center text-sm text-muted">{{ t('invite.alreadyActive') }}</p>
      <div class="grid gap-1">
        <UButton to="/login" color="neutral" variant="outline" size="lg" class="w-full justify-center" :label="t('invite.signIn')" />
        <UButton to="/forgot-password" color="neutral" variant="link" class="justify-center" :label="t('invite.forgotPassword')" />
      </div>
    </div>

    <div v-else-if="state === 'accountUnavailable'" class="grid gap-4">
      <UAlert role="alert" color="error" variant="subtle" icon="i-lucide-user-x" :title="t('invite.accountUnavailableTitle')" :description="t('invite.accountUnavailableBody')" />
      <div class="grid gap-1">
        <UButton to="/login" color="neutral" variant="outline" size="lg" class="w-full justify-center" :label="t('invite.signIn')" />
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
      <UButton :to="loginHref" size="lg" class="w-full justify-center" :label="t('invite.signIn')" />
    </div>
  </SharedStandalonePage>
</template>

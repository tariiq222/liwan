<script setup lang="ts">
import { MIN_PASSWORD_LENGTH } from '@liwan/contracts'
import { accountLinkFailure, useAccountPublic } from '@/composables/useAccountPublic'

// The emailed invitation link: the invitee sets a password. The token alone authorizes it; the holder
// verifies a mobile number later, from the account page, before it can carry a sign-in code.
definePageMeta({ layout: false, access: 'public' })

const TOKEN_STORAGE_KEY = 'liwan:join:token'

const { t } = useI18n()
const { branding } = useBranding()
const route = useRoute()
const { checkToken, acceptInvitation } = useAccountPublic()
const token = ref(typeof route.query.token === 'string' ? route.query.token : '')
const password = ref('')
const confirm = ref('')
const passwordTouched = ref(false)
const confirmTouched = ref(false)
const submitted = ref(false)
const pending = ref(false)
const state = ref<'checking' | 'form' | 'invalid' | 'success'>('checking')
// A refused password or an unreachable service keeps the form; the latter keeps the typed values so the same button retries.
const formError = ref<'passwordRejected' | 'unavailable' | null>(null)
const login = ref<string | null>(null)
const hydrated = useHydrated()

useHead(() => ({ title: `${t('accountLink.join.title')} — ${branding.value?.name ?? t('app.productName')}` }))

const lengthOk = computed(() => password.value.trim().length >= MIN_PASSWORD_LENGTH)
const matchOk = computed(() => !!confirm.value && password.value === confirm.value)
// Each rule shows an icon and a state text for assistive technology, never the colour alone.
const passwordRules = computed(() => [
  { label: t('accountLink.ruleLength'), met: lengthOk.value },
  { label: t('accountLink.ruleMatch'), met: matchOk.value },
])
const passwordError = computed(() => ((submitted.value || passwordTouched.value) && !lengthOk.value ? t('accountLink.ruleLength') : undefined))
const confirmError = computed(() => ((submitted.value || confirmTouched.value) && !matchOk.value ? t('accountLink.ruleMatch') : undefined))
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

function stripTokenFromUrl() {
  if (typeof window === 'undefined') return
  const url = new URL(window.location.href)
  if (!url.searchParams.has('token')) return
  url.searchParams.delete('token')
  const next = url.pathname + (url.searchParams.toString() ? `?${url.searchParams.toString()}` : '') + url.hash
  history.replaceState(null, '', next)
}

// Move `?token=` into sessionStorage and strip it from the URL so it stays out of browser history while surviving reloads,
// then check whether the link is still usable. If the check itself fails, show the form anyway: accepting still validates it.
onMounted(async () => {
  const fromQuery = typeof route.query.token === 'string' ? route.query.token : ''
  if (fromQuery) {
    token.value = fromQuery
    storeToken(fromQuery)
    stripTokenFromUrl()
  } else if (!token.value) {
    token.value = readStoredToken()
  }
  if (!token.value) {
    clearStoredToken()
    state.value = 'invalid'
    return
  }
  try {
    const usable = await checkToken(token.value, 'invite')
    if (usable) {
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
  let keepValues = false
  try {
    login.value = await acceptInvitation({ token: token.value, password: password.value })
    clearStoredToken()
    state.value = 'success'
  } catch (error) {
    const failure = accountLinkFailure(error)
    if (failure === 'weak_password') formError.value = 'passwordRejected'
    else if (failure === 'unavailable') { formError.value = 'unavailable'; keepValues = true }
    else { clearStoredToken(); state.value = 'invalid' }
  } finally {
    if (!keepValues) {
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
        <h1 class="font-display text-2xl font-bold text-highlighted">{{ t('accountLink.join.title') }}</h1>
      </div>
    </template>

    <div v-if="state === 'checking'" role="status" class="flex flex-col items-center justify-center gap-3 py-2 text-center text-sm text-muted">
      <SharedSaduLoader />
      <span>{{ t('accountLink.checking') }}</span>
    </div>

    <form v-else-if="state === 'form'" class="liwan-form" novalidate @submit.prevent="submit">
      <p class="-mt-2 text-center text-sm text-muted">{{ t('accountLink.join.subtitle') }}</p>
      <UFormField :label="t('accountLink.passwordLabel')" name="password" :error="passwordError" required>
        <AuthPasswordInput
          id="password"
          v-model="password"
          autocomplete="new-password"
          maxlength="256"
          autofocus
          :disabled="!hydrated || pending"
          @blur="passwordTouched = true"
        />
      </UFormField>
      <UFormField :label="t('accountLink.confirmLabel')" name="confirm" :error="confirmError" required>
        <AuthPasswordInput
          id="confirm"
          v-model="confirm"
          autocomplete="new-password"
          maxlength="256"
          :disabled="!hydrated || pending"
          @blur="confirmTouched = true"
        />
      </UFormField>
      <div class="text-sm text-muted">
        <p class="font-medium">{{ t('accountLink.rulesTitle') }}</p>
        <ul class="mt-1 grid gap-1">
          <li v-for="rule in passwordRules" :key="rule.label" class="flex items-center gap-2" :class="rule.met ? 'text-success' : ''">
            <UIcon :name="rule.met ? 'i-lucide-check' : 'i-lucide-x'" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ rule.label }}</span>
            <span class="sr-only">{{ rule.met ? t('accountLink.ruleMet') : t('accountLink.ruleUnmet') }}</span>
          </li>
        </ul>
      </div>
      <UAlert v-if="formError" role="alert" :color="formError === 'unavailable' ? 'warning' : 'error'" variant="subtle" :icon="formError === 'unavailable' ? 'i-lucide-cloud-off' : 'i-lucide-circle-alert'" :title="t(`accountLink.${formError}Title`)" :description="t(`accountLink.${formError}Body`)" />
      <UButton type="submit" size="xl" class="w-full justify-center" :disabled="!hydrated || pending" :loading="pending" :label="formError === 'unavailable' ? t('accountLink.retry') : t('accountLink.join.submit')" />
    </form>

    <div v-else-if="state === 'invalid'" class="grid gap-4">
      <UAlert role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('accountLink.join.invalidTitle')" :description="t('accountLink.join.invalidBody')" />
      <div class="grid gap-1">
        <UButton to="/login" color="neutral" variant="outline" size="xl" class="w-full justify-center" :label="t('accountLink.signIn')" />
        <UButton to="/forgot-password" color="neutral" variant="link" class="justify-center" :label="t('invite.forgotPassword')" />
      </div>
    </div>

    <div v-else class="grid gap-4">
      <UAlert role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('accountLink.join.successTitle')">
        <template #description>
          <p>{{ t('accountLink.join.successBody') }}</p>
          <p v-if="login" class="mt-1 font-medium text-highlighted">
            <i18n-t keypath="accountLink.join.successLogin" tag="span">
              <template #login><bdi dir="ltr">{{ login }}</bdi></template>
            </i18n-t>
          </p>
        </template>
      </UAlert>
      <UButton :to="loginHref" size="xl" class="w-full justify-center" :label="t('accountLink.signIn')" />
    </div>
  </SharedStandalonePage>
</template>

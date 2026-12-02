<script setup lang="ts">
import { signupOfferTotals, type SignupApp, type SignupIncludedApp, type SignupOffer, type SignupOptionalApp } from '@/utils/subscription'
import type { FormError } from '@nuxt/ui'
import { ForgotPasswordInputSchema } from '@liwan/contracts'
import { errorCode, errorSeconds, normalizeCode } from '@/components/auth/loginFlow'
import { useResendWait } from '@/components/auth/useResendWait'
import { workspaceSuffixFromHost } from '@/components/auth/workspaceHost'
import { normalizeMobileInput } from '@/composables/useMe'
import { suggestWorkspaceSlug, workspaceSlugShapeOk } from '@/utils/workspaceSlug'

definePageMeta({ layout: false, access: 'public' })

type Step = 'details' | 'verify' | 'preparing'
type Action = 'terms' | 'offer' | 'check-slug' | 'start' | 'resend' | 'verify' | 'complete' | 'status'
type Channel = 'sms' | 'email'
type SlugState = 'idle' | 'checking' | 'available' | 'unavailable' | 'invalid'
type Preparing = 'preparing' | 'delayed' | 'failed' | 'ready'

const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const requestUrl = useRequestURL()
const workspaceSuffix = computed(() => workspaceSuffixFromHost(requestUrl.hostname) ?? '.liwan.sa')
const step = ref<Step>('details')
const heading = ref<HTMLHeadingElement>()
const details = reactive({ company_name: '', admin_name: '', email: '', mobile: '', slug: '', accept_terms: false })
// The legal pages and terms version the vendor currently sets; the server refuses a start that does not echo this version.
type SignupConfig = { legal_base_url: string; terms_version: string; human_check?: { site_key: string; script_url: string } }
const legal = ref<SignupConfig>()
const offer = ref<SignupOffer>()
const offerLoading = ref(false)
const selectedApps = ref<SignupApp[]>([])
const offerTotals = computed(() => offer.value
  ? signupOfferTotals(offer.value, selectedApps.value)
  : { subtotalMinor: 0, taxMinor: 0, totalMinor: 0, requiresAppSelection: false })
const canSubmitApps = computed(() => !offerTotals.value.requiresAppSelection || selectedApps.value.length > 0)
const currencyExponent = computed(() => offer.value?.currency_exponent ?? 2)
const minorDivisor = computed(() => 10 ** currencyExponent.value)
// Western 0-9 digits in Arabic and English alike (DESIGN.md §7).
const numberLocale = computed(() => (locale.value === 'ar' ? 'ar-SA-u-nu-latn' : locale.value))
const money = computed(() => new Intl.NumberFormat(numberLocale.value, {
  style: 'currency',
  currency: offer.value?.currency ?? 'SAR',
  minimumFractionDigits: currencyExponent.value,
  maximumFractionDigits: currencyExponent.value,
}))
const formatMoney = (minor: number) => money.value.format(minor / minorDivisor.value)
const quantity = computed(() => new Intl.NumberFormat(numberLocale.value))
const vatRate = computed(() => offer.value?.tax.kind === 'vat_exclusive' ? quantity.value.format(offer.value.tax.rate_bps / 100) : undefined)
const offerBaseSummary = computed(() => {
  if (!offer.value) return ''
  const users = offer.value.included_users
  const storageGb = offer.value.included_storage_mb / 1024
  const branches = offer.value.included_extra_branches
  return t('signup.offer.base', {
    users: t('signup.offer.baseUsers', { count: quantity.value.format(users) }, users),
    storage: t('signup.offer.baseStorage', { count: quantity.value.format(storageGb) }),
    branches: t('signup.offer.baseBranches', { count: quantity.value.format(branches) }, branches),
  })
})
const appName = (app: Pick<SignupIncludedApp | SignupOptionalApp, 'name_ar' | 'name_en'>) =>
  locale.value === 'en' ? app.name_en : app.name_ar
function appLimitEntries(limits: Record<string, number | null>): Array<{ key: string; label: string }> {
  return Object.entries(limits).flatMap(([key, value]) => {
    const i18nKey = `signup.offer.limits.${key.replaceAll('.', '_')}`
    if (!te(i18nKey)) return []
    return [{ key, label: t(i18nKey, { count: value == null ? t('signup.offer.unlimited') : quantity.value.format(value) }) }]
  })
}

function chooseApp(id: SignupApp, selected: boolean | 'indeterminate') {
  selectedApps.value = selected === true
    ? [...new Set([...selectedApps.value, id])]
    : selectedApps.value.filter(app => app !== id)
}
// The Turnstile token of the last completed check. It is single-use: every start request spends it, success or not.
const humanToken = ref<string>()
const widget = ref<{ reset: () => void; retry?: () => Promise<void> | void }>()
const humanCheck = computed(() => legal.value?.human_check)
const checkReady = computed(() => !!legal.value && !!humanCheck.value && !!humanToken.value)
const widgetLanguage = computed(() => locale.value === 'en' ? 'en' : 'ar')
const legalPrefix = computed(() => locale.value === 'en' ? '/en' : '')
const termsUrl = computed(() => legal.value ? `${legal.value.legal_base_url}${legalPrefix.value}/terms` : undefined)
const privacyUrl = computed(() => legal.value ? `${legal.value.legal_base_url}${legalPrefix.value}/privacy` : undefined)
const signupId = ref<string>()
const codes = reactive<Record<Channel, string>>({ sms: '', email: '' })
const verified = reactive<Record<Channel, boolean>>({ sms: false, email: false })
const codeErrors = reactive<Record<Channel, string | undefined>>({ sms: undefined, email: undefined })
const waits: Record<Channel, ReturnType<typeof useResendWait>> = { sms: useResendWait(), email: useResendWait() }
const smsWait = waits.sms
const emailWait = waits.email
const confirmingEditDetails = ref(false)
const pending = ref<string>()
const errorKey = ref<string>()
// The refusal the server states about the email field itself; its free-mail list stays on the server.
const emailErrorKey = ref<string>()
const resendCooldownSeconds = 60
const slugState = ref<SlugState>('idle')
const slugTouched = ref(false)
// The suggestion follows the company name and email until the visitor types their own address.
const slugEdited = ref(false)
const preparing = ref<Preparing>('preparing')
const errors: Record<string, string> = {
  invalid: 'signup.errors.invalid',
  invalid_code: 'signup.errors.invalidCode',
  rate_limited: 'signup.errors.rateLimited',
  unavailable: 'signup.errors.unavailable',
  trial_already_used: 'signup.errors.trialAlreadyUsed',
  signup_expired: 'signup.errors.expired',
  terms_not_accepted: 'signup.errors.termsRequired',
  terms_changed: 'signup.errors.termsChanged',
  offer_changed: 'signup.errors.offerChanged',
  human_check_failed: 'signup.errors.humanCheckFailed',
  human_check_unavailable: 'signup.errors.humanCheckUnavailable',
  slug_taken: 'signup.errors.slugTaken',
  verification_incomplete: 'signup.errors.verificationIncomplete',
}

const headingKey = computed(() => step.value === 'preparing' ? `signup.headings.${preparing.value}` : `signup.headings.${step.value}`)
useHead(() => ({ title: `${t(headingKey.value)} — ${t('app.productName')}` }))

watch(step, () => { humanToken.value = undefined; confirmingEditDetails.value = false; heading.value?.focus() }, { flush: 'post' })
watch(() => details.email, () => { emailErrorKey.value = undefined })
watch(() => [details.company_name, details.email] as const, ([company, email]) => {
  if (!slugEdited.value) details.slug = suggestWorkspaceSlug(company, email)
})

let slugTimer: ReturnType<typeof setTimeout> | undefined
// Every change of the address makes the answers of the earlier ones stale: the counter is raised on each change and the
// slug a request was sent for is kept, so a late answer for a value the visitor has left is dropped.
let slugRequest = 0
const currentSlug = () => details.slug.trim().toLowerCase()
watch(() => details.slug, (value) => {
  clearTimeout(slugTimer)
  const mine = ++slugRequest
  const slug = value.trim().toLowerCase()
  if (!slug) { slugState.value = 'idle'; return }
  if (!workspaceSlugShapeOk(slug)) { slugState.value = 'invalid'; return }
  slugState.value = 'checking'
  // The address is checked once typing pauses; only the answer to the latest request for the value still typed is shown.
  slugTimer = setTimeout(async () => {
    const belongs = () => mine === slugRequest && slug === currentSlug()
    try {
      const answer = await request<{ result: SlugState }>('check-slug', { slug })
      if (belongs()) slugState.value = answer.result
    } catch {
      if (belongs()) slugState.value = 'idle'
    }
  }, 400)
})

function editSlug(value: string | number) {
  slugEdited.value = true
  details.slug = String(value)
}

function validateDetails(value: Partial<typeof details>): FormError[] {
  const problems: FormError[] = []
  if (!value.company_name?.trim()) problems.push({ name: 'company_name', message: t('signup.errors.companyRequired') })
  if (!value.admin_name?.trim()) problems.push({ name: 'admin_name', message: t('signup.errors.adminRequired') })
  if (!ForgotPasswordInputSchema.safeParse({ email: value.email }).success) {
    problems.push({ name: 'email', message: t('signup.errors.emailInvalid') })
  }
  if (!/^\+9665[0-9]{8}$/.test(normalizeMobileInput(value.mobile ?? ''))) {
    problems.push({ name: 'mobile', message: t('signup.errors.mobileInvalid') })
  }
  if (!workspaceSlugShapeOk((value.slug ?? '').trim().toLowerCase())) problems.push({ name: 'slug', message: t('signup.errors.slugInvalid') })
  if (!value.accept_terms) problems.push({ name: 'accept_terms', message: t('signup.errors.termsRequired') })
  return problems
}

const slugMessage = computed(() => {
  if (slugState.value === 'available') return t('signup.slug.available')
  if (slugState.value === 'checking') return t('signup.slug.checking')
  return undefined
})
const slugError = computed(() =>
  slugState.value === 'unavailable'
    ? t('signup.slug.unavailable')
    : (slugState.value === 'invalid' && slugTouched.value)
      ? t('signup.errors.slugInvalid')
      : undefined,
)

function resetVerification() {
  signupId.value = undefined
  codes.sms = ''
  codes.email = ''
  verified.sms = false
  verified.email = false
  codeErrors.sms = undefined
  codeErrors.email = undefined
  confirmingEditDetails.value = false
  waits.sms.stop()
  waits.email.stop()
}

function editDetails() {
  resetVerification()
  errorKey.value = undefined
  emailErrorKey.value = undefined
  step.value = 'details'
}

function requestEditDetails() {
  if (verified.sms || verified.email) {
    confirmingEditDetails.value = true
    return
  }
  editDetails()
}

function request<T>(action: Action, body: Record<string, string | boolean | SignupApp[]>) {
  return $fetch<T>(`/api/commercial/signup/${action}`, { method: 'POST', body })
}

async function loadTerms() {
  try { legal.value = await request<SignupConfig>('terms', {}) } catch { errorKey.value = errors.unavailable }
}

function spendHumanToken() {
  humanToken.value = undefined
  widget.value?.reset()
}

async function retryHumanCheck() {
  if (!hydrated.value || pending.value) return
  errorKey.value = undefined
  humanToken.value = undefined
  if (!legal.value?.human_check) {
    await loadTerms()
    return
  }
  await widget.value?.retry?.()
}

async function loadOffer(preserveSelection = false) {
  offerLoading.value = true
  offer.value = undefined
  try {
    const loaded = await request<SignupOffer>('offer', {})
    offer.value = loaded
    const valid = new Set(loaded.apps.map(app => app.id))
    selectedApps.value = preserveSelection
      ? selectedApps.value.filter(id => valid.has(id))
      : loaded.apps.map(app => app.id)
  } catch {
    errorKey.value = errors.unavailable
  } finally {
    offerLoading.value = false
  }
}

async function loadRegistration() {
  errorKey.value = undefined
  await Promise.all([loadTerms(), loadOffer()])
}

let pollTimer: ReturnType<typeof setTimeout> | undefined
let pollStartedAt = 0
// Consecutive reads that did not return a signup; a successful one starts the run again.
let statusFailures = 0
const STATUS_FAILURE_LIMIT = 5
onBeforeUnmount(() => { clearTimeout(pollTimer); clearTimeout(slugTimer) })

/** One status read. Resolves 'signup' while this browser is following a signup, 'none' when it holds none to follow,
 *  'error' when the read itself failed. Only a polling read keeps retrying: a failure there is counted, and the run
 *  ends on the delayed state rather than leaving a spinner on a page nobody is answering. */
async function readStatus(polling = false): Promise<'signup' | 'none' | 'error'> {
  try {
    const answer = await request<{ state: Preparing; handoff_url?: string }>('status', {})
    statusFailures = 0
    preparing.value = answer.state
    // `ready` without a link means the handoff was already spent (another tab, or a link used before): the page says
    // the workspace is ready and lets the visitor sign in from the find-workspace page instead of waiting on nothing.
    if (answer.state === 'ready' && answer.handoff_url) window.location.assign(answer.handoff_url)
    else if (answer.state === 'preparing' || answer.state === 'delayed') schedulePoll()
    return 'signup'
  } catch (error) {
    if (!polling) return errorCode(error) === 'not_found' ? 'none' : 'error'
    statusFailures += 1
    if (statusFailures >= STATUS_FAILURE_LIMIT) preparing.value = 'delayed'
    // A refusal that names its wait (429) sets the next try; the countdown stays under the limit meanwhile.
    else schedulePoll(errorSeconds(error) * 1000)
    return 'error'
  }
}

function schedulePoll(waitMs = 0) {
  clearTimeout(pollTimer)
  // Every 3 seconds for the first two minutes, then every 10 seconds.
  const delay = waitMs || (Date.now() - pollStartedAt < 120_000 ? 3_000 : 10_000)
  pollTimer = setTimeout(() => { void readStatus(true) }, delay)
}

function startPreparing() {
  step.value = 'preparing'
  preparing.value = 'preparing'
  statusFailures = 0
  pollStartedAt = Date.now()
  void readStatus(true)
}

async function checkStatusNow() {
  if (!hydrated.value || pending.value) return
  clearTimeout(pollTimer)
  statusFailures = 0
  pending.value = 'status'
  try {
    await readStatus(true)
  } finally {
    pending.value = undefined
  }
}

onMounted(async () => {
  // A browser that already completed a signup resumes its waiting screen; a read that answers anything else (no
  // cookie, a refusal, an outage) leaves the visitor on the form they came for.
  pollStartedAt = Date.now()
  if (await readStatus() === 'signup') { step.value = 'preparing'; return }
  clearTimeout(pollTimer)
  await loadRegistration()
})

/** "Start a new signup": forgets this browser's link to the old waiting page, then shows the form again. The control
 *  plane keeps its own record; nothing here reaches it. */
async function startNewSignup() {
  if (!hydrated.value || pending.value) return
  pending.value = 'reset'
  clearTimeout(pollTimer)
  try {
    await $fetch('/api/commercial/signup-reset', { method: 'POST' })
  } catch {
    // A link that cannot be cleared is still a link this page stops following; the form is the way on.
  } finally {
    pending.value = undefined
  }
  resetVerification()
  errorKey.value = undefined
  emailErrorKey.value = undefined
  slugState.value = 'idle'
  slugTouched.value = false
  details.accept_terms = false
  preparing.value = 'preparing'
  statusFailures = 0
  step.value = 'details'
  await loadRegistration()
}

async function run(action: string, execute: () => Promise<void>) {
  if (!hydrated.value || pending.value) return
  pending.value = action
  errorKey.value = undefined
  emailErrorKey.value = undefined
  try {
    await execute()
  } catch (error) {
    const code = errorCode(error)
    if (code === 'signup_expired') editDetails()
    if (code === 'offer_changed') {
      editDetails()
      await loadOffer(true)
      if (offer.value) errorKey.value = errors.offer_changed
      return
    }
    if (code === 'terms_changed') {
      // The vendor published new terms while the form was open: show the new links and ask for a fresh acceptance.
      editDetails()
      details.accept_terms = false
      await loadTerms()
      errorKey.value = errors.terms_changed
      return
    }
    if (code === 'business_email_required') {
      emailErrorKey.value = 'signup.errors.businessEmailRequired'
      return
    }
    if (code === 'slug_taken') {
      // Someone took the address between the check and the reservation; both verifications stay, so only the address changes.
      step.value = 'details'
      slugState.value = 'unavailable'
      errorKey.value = errors.slug_taken
      return
    }
    errorKey.value = (code && Object.hasOwn(errors, code) ? errors[code] : undefined) ?? errors.unavailable
    throw error
  } finally {
    pending.value = undefined
  }
}

// Both codes were sent to the details the signup already holds, so after a taken address only the workspace address
// is still open: editing a name or an address here would be dropped by `complete`, which sends the address alone.
const detailsLocked = computed(() => !!signupId.value && verified.sms && verified.email)

async function submitDetails() {
  slugTouched.value = true
  // Back from the verification screen after a taken address: the codes are already confirmed, so only the address is reserved again.
  if (signupId.value && verified.sms && verified.email) {
    if (!workspaceSlugShapeOk(currentSlug())) return
    await complete()
    return
  }
  const version = legal.value?.terms_version
  const token = humanToken.value
  const revision = offer.value?.offer_revision
  if (!revision || !canSubmitApps.value || !version || !details.accept_terms || !token || slugState.value === 'checking' || slugState.value === 'unavailable' || slugState.value === 'invalid') return
  try {
    await run('start', async () => {
      const answer = await request<{ signup_id: string }>('start', {
        offer_revision: revision,
        app_ids: selectedApps.value,
        company_name: details.company_name.trim(),
        admin_name: details.admin_name.trim(),
        email: details.email.trim(),
        mobile: normalizeMobileInput(details.mobile),
        slug: details.slug.trim().toLowerCase(),
        accept_terms: true,
        terms_version: version,
        human_token: token,
      })
      if (!answer.signup_id) throw new Error('Missing signup ID')
      resetVerification()
      signupId.value = answer.signup_id
      waits.sms.start(resendCooldownSeconds)
      waits.email.start(resendCooldownSeconds)
      step.value = 'verify'
    })
  } catch { /* the refusal is shown by run */ } finally {
    spendHumanToken()
  }
}

async function resendCode(channel: Channel) {
  const id = signupId.value
  if (!id || waits[channel].waiting.value || verified[channel]) return
  try {
    await run(`resend-${channel}`, async () => {
      try {
        await request<{ ok: true }>('resend', { signup_id: id, channel })
        codes[channel] = ''
        waits[channel].start(resendCooldownSeconds)
      } catch (error) {
        if (errorCode(error) === 'rate_limited') waits[channel].start(errorSeconds(error) || resendCooldownSeconds)
        throw error
      }
    })
  } catch { /* shown by run */ }
}

async function verifyCode(channel: Channel) {
  const id = signupId.value
  const code = normalizeCode(codes[channel])
  codeErrors[channel] = undefined
  if (!id) return
  if (!code) { codeErrors[channel] = t('signup.errors.codeFormat'); return }
  try {
    await run(`verify-${channel}`, async () => {
      try {
        await request<{ ok: true }>('verify', { signup_id: id, channel, code })
        verified[channel] = true
        codes[channel] = ''
        waits[channel].stop()
      } catch (error) {
        if (errorCode(error) === 'invalid_code') { codeErrors[channel] = t('signup.errors.invalidCode'); errorKey.value = undefined; return }
        throw error
      }
    })
  } catch { /* shown by run */ }
  // Once both channels are confirmed, proceed automatically; the complete button remains as a fallback if this fails.
  if (verified.sms && verified.email && step.value === 'verify') await complete()
}

async function complete() {
  const id = signupId.value
  if (!id || !verified.sms || !verified.email || step.value === 'preparing') return
  // The same refusal as the details step: an address the check already says is taken is answered here instead of
  // spending the reservation on a round trip that ends in `slug_taken` again.
  if (slugState.value === 'unavailable') return
  try {
    await run('complete', async () => {
      // After `slug_taken` the visitor picked another address on the details step; it goes with the completion.
      await request<{ ok: true }>('complete', { signup_id: id, slug: details.slug.trim().toLowerCase() })
      startPreparing()
    })
  } catch { /* shown by run */ }
}

const channels: Channel[] = ['sms', 'email']
const destination = (channel: Channel) => channel === 'sms' ? normalizeMobileInput(details.mobile) : details.email.trim()
</script>

<template>
  <SharedStandalonePage :card-width="step === 'details' ? 'lg' : 'md'">
    <template #header>
      <div class="flex flex-col items-center gap-2 text-center">
        <div class="flex w-full items-center justify-between gap-2">
          <SharedBrandWordmark size="md" />
          <AuthLocaleToggle />
        </div>
        <p v-if="step !== 'preparing'" class="text-xs text-muted">{{ t(`signup.steps.${step}`) }}</p>
        <h1 ref="heading" tabindex="-1" class="font-display text-2xl font-bold text-highlighted">
          {{ t(headingKey) }}
        </h1>
        <p v-if="step === 'details' && offer" class="text-sm text-muted">
          {{ t('signup.trial', { days: quantity.format(offer.trial_days) }, offer.trial_days) }}
        </p>
      </div>
    </template>

    <div class="grid gap-4">
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="t(errorKey)">
        <template v-if="errorKey === errors.trial_already_used" #actions>
          <UButton to="/find-workspace" color="neutral" variant="outline" size="sm" :label="t('signup.findLater')" data-testid="trial-used-find-workspace" />
        </template>
        <template v-else-if="errorKey === errors.human_check_unavailable || errorKey === errors.human_check_failed" #actions>
          <UButton type="button" color="neutral" variant="outline" size="sm" :disabled="!hydrated || !!pending" :label="t('signup.retryHumanCheck')" data-testid="retry-human-check" @click="retryHumanCheck" />
        </template>
      </UAlert>

      <UForm v-if="step === 'details'" :state="details" :validate="validateDetails" novalidate class="liwan-form" @submit="submitDetails" @error="slugTouched = true">
        <fieldset v-if="offer" class="grid gap-3">
          <legend class="mb-2 font-semibold text-highlighted">{{ t('signup.offer.title') }}</legend>
          <div v-if="offer.included_apps.length" class="grid gap-2">
            <p class="text-sm font-medium text-highlighted">{{ t('signup.offer.includedApps') }}</p>
            <SharedSubCard v-for="app in offer.included_apps" :key="app.id" :data-testid="`included-app-${app.id}`">
              <p class="font-medium text-highlighted">{{ appName(app) }}</p>
              <p v-if="te(`signup.offer.apps.${app.id}.description`)" class="mt-1 text-sm text-muted">{{ t(`signup.offer.apps.${app.id}.description`) }}</p>
              <ul v-if="appLimitEntries(app.limits).length" class="mt-1 text-sm text-muted">
                <li v-for="entry in appLimitEntries(app.limits)" :key="entry.key">{{ entry.label }}</li>
              </ul>
            </SharedSubCard>
          </div>
          <i18n-t v-if="offer.base_monthly_minor > 0" keypath="signup.offer.basePrice" tag="p" class="text-sm" data-testid="offer-base-price">
            <template #price><bdi dir="ltr">{{ formatMoney(offer.base_monthly_minor) }}</bdi></template>
          </i18n-t>
          <SharedSubCard v-for="app in offer.apps" :key="app.id" :data-testid="`optional-app-${app.id}`">
            <UCheckbox
              :model-value="selectedApps.includes(app.id)" :disabled="!hydrated || !!pending || detailsLocked"
              :label="appName(app)" @update:model-value="chooseApp(app.id, $event)"
            />
            <p v-if="te(`signup.offer.apps.${app.id}.description`)" class="mt-1 text-sm text-muted">{{ t(`signup.offer.apps.${app.id}.description`) }}</p>
            <i18n-t keypath="signup.offer.month" tag="p" class="mt-1 text-sm">
              <template #price><bdi dir="ltr">{{ formatMoney(app.monthly_minor) }}</bdi></template>
            </i18n-t>
            <ul v-if="appLimitEntries(app.limits).length" class="mt-1 text-sm text-muted">
              <li v-for="entry in appLimitEntries(app.limits)" :key="entry.key">{{ entry.label }}</li>
            </ul>
          </SharedSubCard>
          <p v-if="offerTotals.requiresAppSelection && !canSubmitApps" role="alert" class="text-sm text-error" data-testid="offer-app-required">
            {{ t('signup.offer.selectAtLeastOne') }}
          </p>
          <p class="text-sm text-muted">{{ offerBaseSummary }}</p>
          <p class="text-sm text-muted">{{ t('signup.offer.after') }}</p>
          <i18n-t keypath="signup.offer.total" tag="p" role="status" class="font-semibold text-highlighted">
            <template #today><bdi dir="ltr">{{ formatMoney(0) }}</bdi></template>
            <template #monthly><bdi dir="ltr">{{ formatMoney(offerTotals.totalMinor) }}</bdi></template>
          </i18n-t>
          <i18n-t v-if="offer.tax.kind === 'vat_exclusive'" keypath="signup.offer.vatNote" tag="p" class="text-xs text-muted" data-testid="offer-vat-note">
            <template #rate><bdi dir="ltr">{{ vatRate }}</bdi></template>
            <template #tax><bdi dir="ltr">{{ formatMoney(offerTotals.taxMinor) }}</bdi></template>
          </i18n-t>
        </fieldset>
        <p v-else-if="offerLoading" role="status" class="text-sm text-muted">{{ t('signup.offer.loading') }}</p>
        <UButton v-if="!offerLoading && (!offer || !legal)" type="button" color="neutral" variant="outline" :disabled="!hydrated" :label="t('signup.offer.retry')" @click="loadRegistration" />
        <UFormField name="company_name" :label="t('signup.companyName')" required>
          <UInput v-model="details.company_name" autocomplete="organization" class="w-full" :disabled="!hydrated || !!pending || detailsLocked" />
        </UFormField>
        <UFormField name="admin_name" :label="t('signup.adminName')" required>
          <UInput v-model="details.admin_name" autocomplete="name" class="w-full" :disabled="!hydrated || !!pending || detailsLocked" />
        </UFormField>
        <UFormField name="email" :label="t('signup.email')" :error="emailErrorKey ? t(emailErrorKey) : undefined" required>
          <UInput v-model="details.email" type="email" inputmode="email" :placeholder="t('signup.emailPlaceholder')" autocomplete="email" dir="ltr" class="w-full text-start" :disabled="!hydrated || !!pending || detailsLocked" />
        </UFormField>
        <UFormField name="mobile" :label="t('signup.mobile')" :help="t('signup.mobileHelp')" required>
          <UInput v-model="details.mobile" type="tel" inputmode="tel" placeholder="+966 5X XXX XXXX" autocomplete="tel" dir="ltr" class="w-full text-start" :disabled="!hydrated || !!pending || detailsLocked" />
        </UFormField>
        <UFormField name="slug" :label="t('signup.slug.label')" :error="slugError" required>
          <UInput
            id="slug" :model-value="details.slug" autocomplete="off" autocapitalize="off" spellcheck="false" dir="ltr" maxlength="30"
            class="w-full text-start" :disabled="!hydrated || !!pending" data-testid="workspace-slug" @update:model-value="editSlug" @blur="slugTouched = true"
          />
          <template #help>
            <span class="grid gap-1">
              <i18n-t keypath="signup.slug.preview" tag="span">
                <template #address>
                  <bdi dir="ltr" class="font-medium text-highlighted">{{ currentSlug() || 'company' }}{{ workspaceSuffix }}</bdi>
                </template>
              </i18n-t>
              <span>{{ slugMessage ?? t('signup.slug.help') }}</span>
            </span>
          </template>
        </UFormField>
        <UAlert v-if="detailsLocked" color="info" variant="subtle" role="status" :title="t('signup.errors.detailsLocked')" />
        <UFormField name="accept_terms">
          <UCheckbox v-model="details.accept_terms" :disabled="!hydrated || !!pending || !legal || detailsLocked" data-testid="accept-terms">
            <template #label>
              <i18n-t keypath="signup.acceptTerms" tag="span">
                <template #terms>
                  <a v-if="termsUrl" :href="termsUrl" target="_blank" rel="noopener" class="text-primary underline">{{ t('signup.termsLink') }}</a>
                  <span v-else>{{ t('signup.termsLink') }}</span>
                </template>
                <template #privacy>
                  <a v-if="privacyUrl" :href="privacyUrl" target="_blank" rel="noopener" class="text-primary underline">{{ t('signup.privacyLink') }}</a>
                  <span v-else>{{ t('signup.privacyLink') }}</span>
                </template>
              </i18n-t>
            </template>
          </UCheckbox>
        </UFormField>
        <AuthTurnstileWidget
          v-if="humanCheck && !(signupId && verified.sms && verified.email)" ref="widget" :site-key="humanCheck.site_key" :script-url="humanCheck.script_url" :language="widgetLanguage"
          :label="t('signup.humanCheck')" @verified="humanToken = $event" @cleared="humanToken = undefined" @failed="errorKey = errors.human_check_unavailable"
        />
        <UButton
          type="submit" size="lg" class="w-full justify-center"
          :disabled="!hydrated || !!pending || !offer || !canSubmitApps || slugState === 'checking' || slugState === 'unavailable' || (!(signupId && verified.sms && verified.email) && !checkReady)"
          :loading="pending === 'start' || pending === 'complete'" :label="t('signup.offer.begin')"
        />
        <UButton to="/find-workspace" color="neutral" variant="link" class="w-full justify-center" :label="t('signup.alreadyHaveWorkspace')" data-testid="signup-find-workspace" />
      </UForm>

      <template v-else-if="step === 'verify'">
        <p class="text-sm text-muted">{{ t('signup.verifyIntro') }}</p>
        <SharedSubCard v-for="channel in channels" :key="channel" class="grid gap-2" :data-testid="`verify-${channel}`">
          <p class="text-sm">
            <i18n-t :keypath="`signup.sent.${channel}`" tag="span">
              <template #destination><bdi dir="ltr" class="wrap-anywhere">{{ destination(channel) }}</bdi></template>
            </i18n-t>
          </p>
          <p v-if="verified[channel]" role="status" class="flex items-center gap-2 text-sm text-success">
            <UIcon name="i-lucide-circle-check" class="size-4 shrink-0" aria-hidden="true" />
            <span>{{ t(`signup.verified.${channel}`) }}</span>
          </p>
          <form v-else class="grid gap-2" novalidate @submit.prevent="verifyCode(channel)">
            <UFormField :name="`code-${channel}`" :label="t(`signup.codeLabel.${channel}`)" :error="codeErrors[channel]" required>
              <UInput :id="`code-${channel}`" v-model="codes[channel]" inputmode="numeric" autocomplete="one-time-code" maxlength="12" dir="ltr" class="w-full text-start" :disabled="!hydrated || !!pending" />
            </UFormField>
            <div class="flex flex-wrap gap-2">
              <UButton type="submit" :disabled="!hydrated || !!pending" :loading="pending === `verify-${channel}`" :label="t('signup.verify')" />
              <UButton
                type="button" color="neutral" variant="outline" :disabled="!hydrated || !!pending || (channel === 'sms' ? smsWait.waiting.value : emailWait.waiting.value)"
                :loading="pending === `resend-${channel}`"
                :label="(channel === 'sms' ? smsWait.waiting.value : emailWait.waiting.value)
                  ? t('signup.resendIn', { seconds: channel === 'sms' ? smsWait.seconds.value : emailWait.seconds.value }, channel === 'sms' ? smsWait.seconds.value : emailWait.seconds.value)
                  : t('signup.resend')"
                @click="resendCode(channel)"
              />
            </div>
          </form>
        </SharedSubCard>
        <UButton
          type="button" size="lg" class="w-full justify-center" :disabled="!hydrated || !!pending || !verified.sms || !verified.email"
          :loading="pending === 'complete'" :label="t('signup.complete')" @click="complete"
        />
        <SharedInlineConfirm
          v-if="confirmingEditDetails"
          color="warning"
          :title="t('signup.editDetailsConfirmTitle')"
          :description="t('signup.editDetailsConfirmBody')"
          :confirm-label="t('signup.editDetailsConfirmAction')"
          @confirm="editDetails"
          @cancel="confirmingEditDetails = false"
        />
        <UButton v-else type="button" color="neutral" variant="link" class="w-full justify-center" :disabled="!hydrated || !!pending" :label="t('signup.editDetails')" @click="requestEditDetails" />
      </template>

      <template v-else>
        <div v-if="preparing === 'preparing'" role="status" class="flex flex-col items-center justify-center gap-3 py-2 text-center text-sm text-muted">
          <SharedSaduLoader />
          <span>{{ t('signup.preparing.body') }}</span>
        </div>
        <UAlert v-else-if="preparing === 'ready'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('signup.preparing.readyTitle')" :description="t('signup.preparing.readyBody')" />
        <UAlert v-else-if="preparing === 'delayed'" role="status" color="warning" variant="subtle" icon="i-lucide-clock" :title="t('signup.preparing.delayedTitle')" :description="t('signup.preparing.delayedBody')" />
        <UAlert v-else role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('signup.preparing.failedTitle')" :description="t('signup.preparing.failedBody')" />
        <UButton
          v-if="preparing === 'delayed'"
          type="button" color="neutral" variant="outline" size="lg" class="w-full justify-center"
          :disabled="!hydrated || !!pending" :loading="pending === 'status'"
          :label="t('signup.preparing.checkStatusNow')" data-testid="check-status-now"
          @click="checkStatusNow"
        />
        <p v-if="preparing !== 'ready'" class="text-center text-sm text-muted">{{ t('signup.trialStarts') }}</p>
        <template v-if="preparing !== 'preparing'">
          <UButton to="/find-workspace" color="neutral" variant="link" class="justify-center" :label="t('signup.findLater')" />
          <UButton
            type="button" color="neutral" variant="link" class="justify-center" :disabled="!hydrated || !!pending"
            :loading="pending === 'reset'" :label="t('signup.startOver')" @click="startNewSignup"
          />
        </template>
      </template>
    </div>
  </SharedStandalonePage>
</template>

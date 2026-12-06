<script setup lang="ts">
import { signupOfferTotals, type SignupApp, type SignupIncludedApp, type SignupOffer, type SignupOptionalApp, type SignupStatus } from '@/utils/subscription'
import type { FormError } from '@nuxt/ui'
import { ForgotPasswordInputSchema } from '@liwan/contracts'
import { CODE_INPUT_UI, errorCode, errorSeconds, normalizeCode } from '@/components/auth/loginFlow'
import { useResendWait } from '@/components/auth/useResendWait'
import { workspaceSuffixFromHost } from '@/components/auth/workspaceHost'
import { normalizeMobileInput } from '@/composables/useMe'
import { suggestWorkspaceSlug, workspaceSlugShapeOk } from '@/utils/workspaceSlug'

definePageMeta({ layout: false, access: 'public' })

type Step = 'details' | 'apps' | 'verify' | 'preparing'
type Action = 'terms' | 'offer' | 'check-slug' | 'start' | 'resend' | 'verify' | 'complete' | 'status'
type Channel = 'sms' | 'email'
type SlugState = 'idle' | 'checking' | 'available' | 'unavailable' | 'invalid'
type Preparing = 'preparing' | 'delayed' | 'failed' | 'ready'

const { t, te, locale } = useI18n()
const hydrated = useHydrated()
const requestUrl = useRequestURL()
const workspaceSuffix = computed(() => workspaceSuffixFromHost(requestUrl.hostname) ?? '.liwan.sa')
const step = ref<Step>('details')
const page = ref<{ focusHeading: () => void }>()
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
const baseLabels = computed(() => {
  if (!offer.value) return undefined
  const users = offer.value.included_users
  const branches = offer.value.included_extra_branches
  return {
    users: t('signup.offer.baseUsers', { count: quantity.value.format(users) }, users),
    storage: t('signup.offer.baseStorage', { count: quantity.value.format(offer.value.included_storage_mb / 1024) }),
    branches: t('signup.offer.baseBranches', { count: quantity.value.format(branches) }, branches),
  }
})
const offerBaseSummary = computed(() => baseLabels.value ? t('signup.offer.base', baseLabels.value) : '')
// The apps section is only worth showing when the offer has apps to include or to choose from; an offer without any has nothing to total.
const offerHasApps = computed(() => !!offer.value && (offer.value.apps.length > 0 || offer.value.included_apps.length > 0))
// The card on the brand half: the same included quantities as the offer, one icon row each.
const summaryItems = computed(() => {
  if (!offer.value || !baseLabels.value) return []
  const appCount = offer.value.apps.length + offer.value.included_apps.length
  return [
    { icon: 'i-lucide-users', label: baseLabels.value.users },
    { icon: 'i-lucide-database', label: baseLabels.value.storage },
    { icon: 'i-lucide-building-2', label: baseLabels.value.branches },
    ...(appCount ? [{ icon: 'i-lucide-layout-grid', label: t('signup.summary.apps', { count: quantity.value.format(appCount) }, appCount) }] : []),
  ]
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
const stage = ref<SignupStatus['stage']>()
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

const totalSteps = computed(() => (offer.value && !offerHasApps.value ? 3 : 4))
const stepNumber = computed(() => totalSteps.value === 4
  ? ({ details: 1, apps: 2, verify: 3, preparing: 4 })[step.value]
  : ({ details: 1, apps: 1, verify: 2, preparing: 3 })[step.value])
const brand = computed(() => {
  const trialBrand = {
    headline: t('auth.brandHeadline'),
    lead: offer.value ? t('signup.trial', { days: quantity.value.format(offer.value.trial_days) }, offer.value.trial_days) : undefined,
  }
  return ({
    details: trialBrand,
    apps: trialBrand,
    verify: { headline: t('signup.brand.verifyHeadline'), lead: t('signup.brand.verifyLead') },
    preparing: { headline: t('signup.brand.preparingHeadline'), lead: t('signup.brand.preparingLead') },
  })[step.value]
})
const subtitle = computed(() => (step.value === 'preparing' && preparing.value !== 'preparing' ? undefined : t(`signup.subtitles.${step.value}`)))

watch(step, () => { humanToken.value = undefined; confirmingEditDetails.value = false; page.value?.focusHeading() }, { flush: 'post' })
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
  triedCodes.sms = null
  triedCodes.email = null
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
    const answer = await request<SignupStatus | undefined>('status', {})
    // 204 without a body: this browser follows no signup. A polling read that loses its signup counts as a failed read.
    if (!answer) {
      if (!polling) return 'none'
      throw new Error('no signup to follow')
    }
    statusFailures = 0
    preparing.value = answer.state
    stage.value = answer.stage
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
  stage.value = undefined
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
  stage.value = undefined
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
      resetVerification()
      errorKey.value = undefined
      emailErrorKey.value = undefined
      await loadOffer(true)
      step.value = offerHasApps.value ? 'apps' : 'details'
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
      step.value = 'details'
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
const usesAppsStep = computed(() => !detailsLocked.value && (!offer.value || offerHasApps.value))

function backToDetails() {
  errorKey.value = undefined
  step.value = 'details'
}

function continueToApps() {
  slugTouched.value = true
  if (!hydrated.value || pending.value || !offer.value || !legal.value) return
  if (emailErrorKey.value) return
  if (slugState.value === 'checking' || slugState.value === 'unavailable' || slugState.value === 'invalid') return
  if (validateDetails(details).length > 0) return
  errorKey.value = undefined
  step.value = 'apps'
}

async function handleDetailsSubmit() {
  if (usesAppsStep.value) {
    continueToApps()
    return
  }
  await submitDetails()
}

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
        triedCodes[channel] = null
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

// A complete code verifies itself (typed, pasted or filled in from the SMS); each code is tried once, so a refused one waits for an edit.
// The verify button appears for a code already tried, so a correct code that failed on the network or a 429/503 can be sent again.
const channels: Channel[] = ['sms', 'email']
const triedCodes = reactive<Record<Channel, string | null>>({ sms: null, email: null })
watch([() => codes.sms, () => codes.email, pending], () => {
  if (step.value !== 'verify' || pending.value) return
  for (const channel of channels) {
    const code = normalizeCode(codes[channel])
    if (!code || verified[channel] || triedCodes[channel] === code) continue
    triedCodes[channel] = code
    void verifyCode(channel)
    return
  }
})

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

const destination = (channel: Channel) => channel === 'sms' ? normalizeMobileInput(details.mobile) : details.email.trim()
</script>

<template>
  <SharedStandalonePage
    ref="page" variant="split" :headline="brand.headline" :lead="brand.lead" :title="t(headingKey)" :subtitle="subtitle"
    :step="stepNumber" :steps="totalSteps" :step-label="t('signup.steps.label', { step: stepNumber, total: totalSteps })"
  >
    <template #brand-extra>
      <AuthSignupTrialSummary
        v-if="(step === 'details' || step === 'apps') && offer" :title="t('signup.summary.title')" :price="formatMoney(0)"
        :period="t('signup.summary.forDays', { days: quantity.format(offer.trial_days) }, offer.trial_days)" :items="summaryItems"
      />
    </template>
    <template #topbar-start>
      <UButton
        v-if="step === 'details'" to="/find-workspace" color="neutral" variant="link" class="px-0"
        :label="t('signup.alreadyHaveWorkspace')" data-testid="signup-find-workspace"
      />
      <UButton
        v-else-if="step === 'apps'" type="button" color="neutral" variant="link" class="px-0"
        :disabled="!hydrated || !!pending" :label="t('signup.backToDetails')" data-testid="signup-back-details" @click="backToDetails"
      />
      <UButton
        v-else-if="step === 'verify' && !confirmingEditDetails" type="button" color="neutral" variant="link" class="px-0"
        :disabled="!hydrated || !!pending" :label="t('signup.editDetails')" @click="requestEditDetails"
      />
    </template>
    <template #topbar-end><AuthLocaleToggle /></template>

    <div class="grid gap-5">
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="t(errorKey)">
        <template v-if="errorKey === errors.trial_already_used" #actions>
          <UButton to="/find-workspace" color="neutral" variant="outline" size="sm" :label="t('signup.findLater')" data-testid="trial-used-find-workspace" />
        </template>
        <template v-else-if="errorKey === errors.human_check_unavailable || errorKey === errors.human_check_failed" #actions>
          <UButton type="button" color="neutral" variant="outline" size="sm" :disabled="!hydrated || !!pending" :label="t('signup.retryHumanCheck')" data-testid="retry-human-check" @click="retryHumanCheck" />
        </template>
      </UAlert>

      <UForm v-if="step === 'details'" :state="details" :validate="validateDetails" novalidate class="liwan-form" @submit="handleDetailsSubmit" @error="slugTouched = true">
        <UButton v-if="!offerLoading && (!offer || !legal)" type="button" color="neutral" variant="outline" size="xl" class="w-full justify-center" :disabled="!hydrated" :label="t('signup.offer.retry')" @click="loadRegistration" />
        <div class="grid gap-4">
          <UFormField name="company_name" :label="t('signup.companyName')" required>
            <UInput v-model="details.company_name" autocomplete="organization" size="xl" class="w-full" :disabled="!hydrated || !!pending || detailsLocked" />
          </UFormField>
          <UFormField name="admin_name" :label="t('signup.adminName')" required>
            <UInput v-model="details.admin_name" autocomplete="name" size="xl" class="w-full" :disabled="!hydrated || !!pending || detailsLocked" />
          </UFormField>
          <UFormField name="email" :label="t('signup.email')" :error="emailErrorKey ? t(emailErrorKey) : undefined" required>
            <UInput v-model="details.email" type="email" inputmode="email" :placeholder="t('signup.emailPlaceholder')" autocomplete="email" dir="ltr" size="xl" class="w-full text-start" :disabled="!hydrated || !!pending || detailsLocked" />
          </UFormField>
          <UFormField name="mobile" :label="t('signup.mobile')" required>
            <UInput v-model="details.mobile" type="tel" inputmode="tel" placeholder="+966 5X XXX XXXX" autocomplete="tel" dir="ltr" size="xl" class="w-full text-start" :disabled="!hydrated || !!pending || detailsLocked" />
          </UFormField>
          <UFormField name="slug" :label="t('signup.slug.label')" :error="slugError" required>
            <div dir="ltr" class="flex w-full items-stretch">
              <UInput
                id="slug" :model-value="details.slug" autocomplete="off" autocapitalize="off" spellcheck="false" dir="ltr" maxlength="30" size="xl"
                :ui="{ base: 'rounded-e-none focus-visible:relative focus-visible:z-1' }" class="min-w-0 flex-1 text-start" :disabled="!hydrated || !!pending" data-testid="workspace-slug" @update:model-value="editSlug" @blur="slugTouched = true"
              />
              <span class="inline-flex shrink-0 items-center rounded-e-control bg-elevated/60 px-3.5 text-sm text-muted ring-[1.5px] ring-inset ring-(--ui-border) -ms-px select-none" data-testid="workspace-slug-suffix">
                {{ workspaceSuffix }}
              </span>
            </div>
            <template #help>{{ slugMessage ?? t('signup.slug.help') }}</template>
          </UFormField>
        </div>
        <UAlert v-if="detailsLocked" color="info" variant="subtle" role="status" :title="t('signup.errors.detailsLocked')" />
        <UFormField name="accept_terms">
          <UCheckbox
            v-model="details.accept_terms" size="lg" :ui="{ label: 'text-sm leading-relaxed text-default cursor-pointer' }"
            :disabled="!hydrated || !!pending || !legal || detailsLocked" data-testid="accept-terms"
          >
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
        <UButton
          v-if="usesAppsStep"
          type="submit" size="xl" class="w-full justify-center"
          :disabled="!hydrated || !!pending || !offer || !legal || slugState === 'checking' || slugState === 'unavailable'"
          :label="t('signup.next')" data-testid="signup-next"
        />
        <template v-else>
          <AuthTurnstileWidget
            v-if="humanCheck && !detailsLocked" ref="widget" :site-key="humanCheck.site_key" :script-url="humanCheck.script_url" :language="widgetLanguage"
            :label="t('signup.humanCheck')" @verified="humanToken = $event" @cleared="humanToken = undefined" @failed="errorKey = errors.human_check_unavailable"
          />
          <UButton
            type="submit" size="xl" class="w-full justify-center"
            :disabled="!hydrated || !!pending || !offer || !canSubmitApps || slugState === 'checking' || slugState === 'unavailable' || (!detailsLocked && !checkReady)"
            :loading="pending === 'start' || pending === 'complete'" :label="detailsLocked ? t('signup.complete') : t('signup.next')" data-testid="signup-details-submit"
          />
        </template>
      </UForm>

      <form v-else-if="step === 'apps'" class="grid gap-5" novalidate @submit.prevent="submitDetails">
        <fieldset v-if="offer && offerHasApps" class="grid gap-3">
          <legend class="sr-only">{{ t('signup.offer.title') }}</legend>
          <div v-if="offer.included_apps.length" class="grid gap-2">
            <p class="text-sm font-medium text-highlighted">{{ t('signup.offer.includedApps') }}</p>
            <SharedSubCard v-for="app in offer.included_apps" :key="app.id" class="grid gap-1 p-4" :data-testid="`included-app-${app.id}`">
              <p class="font-medium text-highlighted">{{ appName(app) }}</p>
              <p v-if="te(`signup.offer.apps.${app.id}.description`)" class="text-sm text-muted">{{ t(`signup.offer.apps.${app.id}.description`) }}</p>
              <ul v-if="appLimitEntries(app.limits).length" class="list-disc space-y-0.5 ps-4 text-sm text-muted marker:text-muted/70">
                <li v-for="entry in appLimitEntries(app.limits)" :key="entry.key">{{ entry.label }}</li>
              </ul>
            </SharedSubCard>
          </div>
          <i18n-t v-if="offer.base_monthly_minor > 0" keypath="signup.offer.basePrice" tag="p" class="text-sm" data-testid="offer-base-price">
            <template #price><bdi dir="ltr">{{ formatMoney(offer.base_monthly_minor) }}</bdi></template>
          </i18n-t>
          <SharedSubCard
            v-for="app in offer.apps" :key="app.id" :selected="selectedApps.includes(app.id)"
            class="grid gap-1.5 p-4 transition-colors" :data-testid="`optional-app-${app.id}`"
          >
            <UCheckbox
              :model-value="selectedApps.includes(app.id)" :disabled="!hydrated || !!pending || detailsLocked"
              size="lg" :ui="{ label: 'text-base font-semibold text-highlighted cursor-pointer' }"
              :label="appName(app)" @update:model-value="chooseApp(app.id, $event)"
            />
            <div class="grid gap-1 ps-8">
              <p v-if="te(`signup.offer.apps.${app.id}.description`)" class="text-sm text-muted">{{ t(`signup.offer.apps.${app.id}.description`) }}</p>
              <i18n-t keypath="signup.offer.month" tag="p" class="text-sm font-medium text-highlighted">
                <template #price><bdi dir="ltr">{{ formatMoney(app.monthly_minor) }}</bdi></template>
              </i18n-t>
              <ul v-if="appLimitEntries(app.limits).length" class="list-disc space-y-0.5 ps-4 text-sm text-muted marker:text-muted/70">
                <li v-for="entry in appLimitEntries(app.limits)" :key="entry.key">{{ entry.label }}</li>
              </ul>
            </div>
          </SharedSubCard>
          <p v-if="offerTotals.requiresAppSelection && !canSubmitApps" role="alert" class="text-sm text-error" data-testid="offer-app-required">
            {{ t('signup.offer.selectAtLeastOne') }}
          </p>
          <SharedSubCard tone="tinted" role="status" class="grid gap-3 p-4" data-testid="offer-summary">
            <div class="flex items-start justify-between gap-3">
              <div class="grid gap-0.5">
                <p class="text-sm font-semibold text-highlighted">{{ t('signup.offer.todayTitle') }}</p>
                <p class="text-xs text-muted">{{ t('signup.offer.todayTrial', { days: quantity.format(offer.trial_days) }, offer.trial_days) }}</p>
              </div>
              <p class="shrink-0 text-lg font-bold text-highlighted tabular-nums"><bdi dir="ltr">{{ formatMoney(0) }}</bdi></p>
            </div>
            <div class="flex items-start justify-between gap-3 border-t border-default pt-3">
              <div class="grid gap-0.5">
                <p class="text-sm font-medium text-highlighted">{{ t('signup.offer.afterTrialTitle') }}</p>
                <p class="text-xs text-muted">{{ t('signup.offer.afterTrialNote') }}</p>
                <i18n-t v-if="offer.tax.kind === 'vat_exclusive'" keypath="signup.offer.vatNote" tag="p" class="text-xs text-muted" data-testid="offer-vat-note">
                  <template #rate><bdi dir="ltr">{{ vatRate }}</bdi></template>
                  <template #tax><bdi dir="ltr">{{ formatMoney(offerTotals.taxMinor) }}</bdi></template>
                </i18n-t>
              </div>
              <div class="grid shrink-0 justify-items-end">
                <p class="text-base font-bold text-highlighted tabular-nums"><bdi dir="ltr">{{ formatMoney(offerTotals.totalMinor) }}</bdi></p>
                <p class="text-xs text-muted">{{ t('signup.offer.perMonth') }}</p>
              </div>
            </div>
            <p class="border-t border-default pt-2.5 text-xs text-muted lg:hidden">{{ offerBaseSummary }}</p>
          </SharedSubCard>
        </fieldset>
        <p v-else-if="offerLoading" role="status" class="text-sm text-muted">{{ t('signup.offer.loading') }}</p>
        <UButton v-if="!offerLoading && (!offer || !legal)" type="button" color="neutral" variant="outline" size="xl" class="w-full justify-center" :disabled="!hydrated" :label="t('signup.offer.retry')" @click="loadRegistration" />
        <AuthTurnstileWidget
          v-if="humanCheck" ref="widget" :site-key="humanCheck.site_key" :script-url="humanCheck.script_url" :language="widgetLanguage"
          :label="t('signup.humanCheck')" @verified="humanToken = $event" @cleared="humanToken = undefined" @failed="errorKey = errors.human_check_unavailable"
        />
        <UButton
          type="submit" size="xl" class="w-full justify-center"
          :disabled="!hydrated || !!pending || !offer || !canSubmitApps || !checkReady"
          :loading="pending === 'start'" :label="t('signup.next')" data-testid="signup-begin"
        />
      </form>

      <template v-else-if="step === 'verify'">
        <SharedSubCard v-for="channel in channels" :key="channel" class="grid gap-3" :data-testid="`verify-${channel}`">
          <div class="flex flex-wrap items-center justify-between gap-2">
            <b class="text-base text-highlighted">{{ t(`signup.codeLabel.${channel}`) }}</b>
            <bdi dir="ltr" class="text-sm text-muted wrap-anywhere">{{ destination(channel) }}</bdi>
          </div>
          <p v-if="verified[channel]" role="status" class="flex items-center gap-2 font-medium text-success">
            <UIcon name="i-lucide-circle-check" class="size-5 shrink-0" aria-hidden="true" />
            <span>{{ t(`signup.verified.${channel}`) }}</span>
          </p>
          <form v-else class="grid gap-3" novalidate @submit.prevent="verifyCode(channel)">
            <p class="text-sm text-muted">{{ t(`signup.codePrompt.${channel}`) }}</p>
            <UFormField :name="`code-${channel}`" :label="t(`signup.codeLabel.${channel}`)" :error="codeErrors[channel]" :ui="{ label: 'sr-only' }" required>
              <UInput :id="`code-${channel}`" v-model="codes[channel]" inputmode="numeric" autocomplete="one-time-code" maxlength="12" dir="ltr" size="xl" :ui="CODE_INPUT_UI" class="w-full" :disabled="!hydrated || !!pending" />
            </UFormField>
            <UButton
              v-if="triedCodes[channel] && triedCodes[channel] === normalizeCode(codes[channel])" type="submit" size="xl" color="neutral" variant="outline"
              class="w-full justify-center" :disabled="!hydrated || !!pending" :loading="pending === `verify-${channel}`" :label="t('signup.verify')"
            />
            <div class="flex items-center justify-between gap-2 text-sm text-muted">
              <span>{{ t('signup.codeValid') }}</span>
              <UButton
                type="button" color="neutral" variant="link" size="sm" class="px-0" :disabled="!hydrated || !!pending || (channel === 'sms' ? smsWait.waiting.value : emailWait.waiting.value)"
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
          type="button" size="xl" class="w-full justify-center" :disabled="!hydrated || !!pending || !verified.sms || !verified.email"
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
      </template>

      <template v-else>
        <template v-if="preparing === 'preparing' || preparing === 'delayed'">
          <AuthSignupProgress v-if="stage" :stage="stage" />
          <div v-else-if="preparing === 'preparing'" role="status" class="flex flex-col items-center justify-center gap-3 py-2 text-center text-sm text-muted">
            <SharedSaduLoader />
            <span>{{ t('signup.preparing.body') }}</span>
          </div>
        </template>
        <UAlert v-if="preparing === 'ready'" role="status" color="success" variant="subtle" icon="i-lucide-circle-check" :title="t('signup.preparing.readyTitle')" :description="t('signup.preparing.readyBody')" />
        <UAlert v-else-if="preparing === 'delayed'" role="status" color="warning" variant="subtle" icon="i-lucide-clock" :title="t('signup.preparing.delayedTitle')" :description="t('signup.preparing.delayedBody')" />
        <UAlert v-else-if="preparing === 'failed'" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="t('signup.preparing.failedTitle')" :description="t('signup.preparing.failedBody')" />
        <UButton
          v-if="preparing === 'delayed'"
          type="button" color="neutral" variant="outline" size="xl" class="w-full justify-center"
          :disabled="!hydrated || !!pending" :loading="pending === 'status'"
          :label="t('signup.preparing.checkStatusNow')" data-testid="check-status-now"
          @click="checkStatusNow"
        />
        <p v-if="preparing !== 'ready'" class="text-sm text-muted">{{ t('signup.trialStarts') }}</p>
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

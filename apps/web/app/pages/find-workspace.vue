<script setup lang="ts">
import type { FormError } from '@nuxt/ui'
import { ForgotPasswordInputSchema } from '@liwan/contracts'
import { errorCode } from '@/components/auth/loginFlow'
import { workspaceLoginUrl, workspaceSuffixFromHost } from '@/components/auth/workspaceHost'
import { workspaceSlugShapeOk } from '@/utils/workspaceSlug'

definePageMeta({ layout: false, access: 'public' })

// The common host's way in for a manager who lost the address of their workspace. The answer is the same sentence whether or not
// the address manages one; the control plane mails the address it holds on record, and only after the human check passed.
type HumanCheckConfig = { human_check?: { site_key: string; script_url: string } }

const { t, locale } = useI18n()
const hydrated = useHydrated()
const requestUrl = useRequestURL()
const workspaceSuffix = computed(() => workspaceSuffixFromHost(requestUrl.hostname))
const heading = ref<HTMLHeadingElement>()
const state = reactive({ email: '' })
const config = ref<HumanCheckConfig>()
const configLoading = ref(false)
// The Turnstile token of the last completed check. It is single-use: every request spends it, success or not.
const humanToken = ref<string>()
const humanCheckFailed = ref(false)
const widget = ref<{ reset: () => void; retry?: () => Promise<void> | void }>()
const humanCheck = computed(() => config.value?.human_check)
const checkReady = computed(() => !!humanCheck.value && !!humanToken.value)
const widgetLanguage = computed(() => locale.value === 'en' ? 'en' : 'ar')
const pending = ref(false)
const sent = ref(false)
const errorKey = ref<string>()
const directSlug = ref('')
const directSlugTouched = ref(false)
const cleanDirectSlug = computed(() => directSlug.value.trim().toLowerCase())
const directSlugValid = computed(() => /^[a-z0-9-]+$/.test(cleanDirectSlug.value) && workspaceSlugShapeOk(cleanDirectSlug.value))
const directSlugError = computed(() => (directSlugTouched.value && !directSlugValid.value ? t('findWorkspace.errors.slugInvalid') : undefined))
const errors: Record<string, string> = {
  invalid: 'findWorkspace.errors.invalid',
  rate_limited: 'findWorkspace.errors.rateLimited',
  unavailable: 'findWorkspace.errors.unavailable',
  human_check_failed: 'findWorkspace.errors.humanCheckFailed',
  human_check_unavailable: 'findWorkspace.errors.humanCheckUnavailable',
}

useHead(() => ({ title: `${t('findWorkspace.title')} — ${t('app.productName')}` }))
watch(sent, (isSent) => { if (isSent) heading.value?.focus() }, { flush: 'post' })

function validate(value: Partial<typeof state>): FormError[] {
  return ForgotPasswordInputSchema.safeParse({ email: value.email }).success ? [] : [{ name: 'email', message: t('findWorkspace.errors.emailInvalid') }]
}

function spendHumanToken() {
  humanToken.value = undefined
  widget.value?.reset()
}

function onHumanVerified(token: string) {
  humanCheckFailed.value = false
  humanToken.value = token
}

function onHumanFailed() {
  humanToken.value = undefined
  humanCheckFailed.value = true
  errorKey.value = errors.human_check_unavailable
}

async function loadHumanCheck() {
  configLoading.value = true
  errorKey.value = undefined
  humanCheckFailed.value = false
  try {
    config.value = await $fetch<HumanCheckConfig>('/api/commercial/signup/terms', { method: 'POST', body: {} })
  } catch {
    errorKey.value = errors.unavailable
  } finally {
    configLoading.value = false
  }
}

async function retryHumanCheck() {
  if (!hydrated.value || pending.value || configLoading.value) return
  if (!config.value?.human_check) {
    await loadHumanCheck()
    return
  }
  errorKey.value = undefined
  humanCheckFailed.value = false
  humanToken.value = undefined
  await widget.value?.retry?.()
}

onMounted(loadHumanCheck)

async function submit() {
  const token = humanToken.value
  if (!hydrated.value || pending.value || !token) return
  pending.value = true
  errorKey.value = undefined
  try {
    await $fetch('/api/invitations/find-workspace', { method: 'POST', body: { email: state.email.trim(), human_token: token } })
    sent.value = true
  } catch (error) {
    const code = errorCode(error)
    errorKey.value = (code && Object.hasOwn(errors, code) ? errors[code] : undefined) ?? errors.unavailable
    if (code === 'human_check_failed' || code === 'human_check_unavailable') humanCheckFailed.value = true
  } finally {
    pending.value = false
    spendHumanToken()
  }
}

function openDirectSlug() {
  directSlugTouched.value = true
  if (!hydrated.value || !directSlugValid.value) return
  const target = workspaceLoginUrl(cleanDirectSlug.value, requestUrl)
  if (target) window.location.assign(target)
}

function another() {
  sent.value = false
  errorKey.value = undefined
  state.email = ''
}
</script>

<template>
  <SharedStandalonePage>
    <template #header>
      <div class="flex flex-col items-center gap-2 text-center">
        <div class="flex w-full items-center justify-between gap-2">
          <SharedBrandWordmark size="md" />
          <AuthLocaleToggle />
        </div>
        <h1 ref="heading" tabindex="-1" class="font-display text-2xl font-bold text-highlighted">{{ t('findWorkspace.title') }}</h1>
        <p v-if="!sent" class="text-sm text-muted">{{ t('findWorkspace.intro') }}</p>
      </div>
    </template>

    <div class="grid gap-4">
      <UAlert v-if="errorKey" role="alert" color="error" variant="subtle" :title="t(errorKey)" />

      <UForm v-if="!sent" :state="state" :validate="validate" novalidate class="liwan-form" @submit="submit">
        <UFormField name="email" :label="t('findWorkspace.email')" required>
          <UInput v-model="state.email" type="email" inputmode="email" autocomplete="email" dir="ltr" class="w-full text-start" :disabled="!hydrated || pending" />
        </UFormField>
        <AuthTurnstileWidget
          v-if="humanCheck" ref="widget" :site-key="humanCheck.site_key" :script-url="humanCheck.script_url" :language="widgetLanguage"
          :label="t('findWorkspace.humanCheck')" @verified="onHumanVerified" @cleared="humanToken = undefined" @failed="onHumanFailed"
        />
        <UButton
          v-if="!configLoading && (!config || humanCheckFailed)"
          type="button" color="neutral" variant="outline" class="w-full justify-center"
          :disabled="!hydrated || pending || configLoading" :label="t('findWorkspace.retry')"
          data-testid="find-workspace-retry"
          @click="retryHumanCheck"
        />
        <UButton type="submit" size="lg" class="w-full justify-center" :disabled="!hydrated || pending || !checkReady" :loading="pending" :label="t('findWorkspace.submit')" />
      </UForm>

      <template v-else>
        <UAlert role="status" color="success" variant="subtle" icon="i-lucide-mail-check" :title="t('findWorkspace.sentTitle')" :description="t('findWorkspace.sent')" />
        <UButton type="button" color="neutral" variant="link" class="w-full justify-center" :label="t('findWorkspace.another')" @click="another" />
      </template>

      <template v-if="!sent && workspaceSuffix">
        <SharedSaduDivider />

        <form class="grid gap-3" novalidate @submit.prevent="openDirectSlug">
          <h2 class="text-sm font-semibold text-highlighted">{{ t('findWorkspace.directTitle') }}</h2>
          <UFormField name="directSlug" :label="t('findWorkspace.directLabel')" :error="directSlugError">
            <UInput
              id="direct-slug" v-model="directSlug" autocomplete="off" autocapitalize="off" spellcheck="false"
              dir="ltr" maxlength="30" :placeholder="t('findWorkspace.directPlaceholder')"
              class="w-full text-start" :disabled="!hydrated" data-testid="find-workspace-slug"
              @blur="directSlugTouched = true"
            />
            <template #help>
              <i18n-t keypath="findWorkspace.directPreview" tag="span">
                <template #address>
                  <bdi dir="ltr" class="font-medium text-highlighted">{{ cleanDirectSlug || 'company' }}{{ workspaceSuffix }}</bdi>
                </template>
              </i18n-t>
            </template>
          </UFormField>
          <UButton
            type="submit" color="neutral" variant="outline" size="lg" class="w-full justify-center"
            :disabled="!hydrated" :label="t('findWorkspace.directSubmit')" data-testid="find-workspace-direct-submit"
          />
        </form>
      </template>

      <UButton to="/register" color="neutral" variant="link" class="justify-center" :label="t('findWorkspace.noWorkspace')" />
    </div>
  </SharedStandalonePage>
</template>

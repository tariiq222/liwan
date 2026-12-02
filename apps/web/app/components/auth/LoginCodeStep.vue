<script setup lang="ts">
import type { LoginChannel, LoginChannels, LoginCodeSent } from '@liwan/contracts'
import { isCompleteCode, normalizeCode, offeredChannels, smsUnavailable } from './loginFlow'
import { useResendWait } from './useResendWait'

// The second sign-in step: choose where the code goes, see the server-masked destination, type the six digits and
// finish. `resend_after`, the channel list and the destination all come from the server's own answers; nothing
// here is a hardcoded window or address.
const props = defineProps<{
  channels: LoginChannels
  channel: LoginChannel | null
  sent: LoginCodeSent | null
  /** A fresh `{seconds}` for every accepted or refused send, so an equal wait still restarts the count. */
  wait: { seconds: number } | null
  pending: boolean
  error: string | null
}>()
const emit = defineEmits<{
  select: [channel: LoginChannel]
  send: []
  verify: [payload: { code: string; remember: boolean }]
  another: []
}>()
const { t } = useI18n()
const hydrated = useHydrated()
const offered = computed(() => offeredChannels(props.channels))
const channelItems = computed(() => offered.value.map(option => ({
  value: option,
  label: t(option === 'sms' ? 'auth.channelSmsOption' : 'auth.channelEmailOption'),
  icon: option === 'sms' ? 'i-lucide-message-square' : 'i-lucide-mail',
  testId: `login-channel-${option}`,
})))
const code = ref('')
const remember = ref(false)
const fieldError = ref<string | null>(null)
const { seconds, waiting, start } = useResendWait()

// Each answer restarts the wait the server asked for; the countdown is that deadline, never a local guess.
watch(() => props.wait, next => start(next?.seconds ?? 0), { immediate: true })
watch(code, () => { fieldError.value = null })

const pendingFocus = ref(Boolean(props.sent))

function focusCodeInput() {
  if (typeof document === 'undefined' || !pendingFocus.value || !props.sent || props.pending || !hydrated.value) return
  const input = document.getElementById('login-code') as HTMLInputElement | null
  if (!input || input.disabled) return
  input.focus()
  pendingFocus.value = false
}

watch(() => props.sent, (next) => {
  pendingFocus.value = Boolean(next)
})

watch([() => props.sent, () => props.pending, hydrated], async ([sent, pending, isHydrated]) => {
  if (!pendingFocus.value || !sent || pending || !isHydrated) return
  await nextTick()
  focusCodeInput()
}, { flush: 'post' })

onMounted(async () => {
  if (!pendingFocus.value || !props.sent || props.pending || !hydrated.value) return
  await nextTick()
  focusCodeInput()
})

function choose(next: string) {
  const option = next as LoginChannel
  if (option === props.channel) return
  fieldError.value = null
  emit('select', option)
}

function submit() {
  if (!hydrated.value || props.pending) return
  const digits = isCompleteCode(code.value) ? normalizeCode(code.value) : null
  fieldError.value = digits ? null : t(code.value.trim() ? 'auth.codeFormat' : 'auth.codeRequired')
  if (digits) emit('verify', { code: digits, remember: remember.value })
}
</script>

<template>
  <div class="grid gap-4">
    <UAlert v-if="props.error" role="alert" color="error" variant="subtle" :title="props.error" />

    <div v-if="offered.length > 1 || smsUnavailable(props.channels)" class="grid gap-2">
      <SharedSegmentedControl
        v-if="offered.length > 1"
        :model-value="props.channel ?? undefined" :items="channelItems" :label="t('auth.channelTitle')"
        :disabled="props.pending" @update:model-value="choose"
      />
      <p v-if="smsUnavailable(props.channels)" class="text-sm text-muted">{{ t('auth.smsUnavailable') }}</p>
    </div>

    <template v-if="props.sent">
      <p class="text-sm text-muted" data-testid="login-destination">
        <i18n-t :keypath="props.sent.channel === 'sms' ? 'auth.codeSentToSms' : 'auth.codeSentToEmail'" tag="span">
          <template #destination><bdi dir="ltr" class="font-medium text-highlighted">{{ props.sent.destination }}</bdi></template>
        </i18n-t>
      </p>
      <UForm :state="{ code }" class="liwan-form" novalidate @submit="submit">
        <UFormField
          :label="t('auth.codeLabel')" name="code" required :error="fieldError ?? undefined"
          :hint="t('auth.codeHint')"
        >
          <UInput
            id="login-code" v-model="code" inputmode="numeric" autocomplete="one-time-code" maxlength="12" dir="ltr"
            class="w-full text-start" data-testid="login-code" :disabled="!hydrated || props.pending"
          />
          <template #error><span v-if="fieldError" role="alert">{{ fieldError }}</span></template>
        </UFormField>
        <div class="grid gap-1">
          <UCheckbox v-model="remember" :label="t('auth.rememberDevice')" :disabled="!hydrated || props.pending" data-testid="login-remember" />
          <p class="text-xs text-muted">{{ t('auth.rememberHint') }}</p>
        </div>
        <p class="text-xs text-muted">{{ t('auth.verifyHint') }}</p>
        <UButton
          type="submit" size="lg" class="w-full justify-center" :label="t('auth.verify')"
          :disabled="!hydrated || props.pending" :loading="props.pending"
        />
      </UForm>
    </template>

    <!-- One polite announcement of the wait: the seconds left, then that a resend is possible. -->
    <p
      v-if="props.sent || waiting" class="text-sm text-muted tabular-nums" role="status" aria-live="polite"
      aria-atomic="true" data-testid="login-resend-wait"
    >
      {{ waiting ? t('auth.resendIn', { seconds }, seconds) : t('auth.resendReady') }}
    </p>

    <UButton
      type="button" size="lg" class="w-full justify-center"
      :color="props.sent ? 'neutral' : 'primary'" :variant="props.sent ? 'outline' : 'solid'"
      :label="props.sent ? t('auth.resendCode') : t('auth.sendCode')"
      :disabled="!hydrated || props.pending || !props.channel || waiting" :loading="props.pending"
      data-testid="login-send"
      @click="emit('send')"
    />
    <UButton type="button" size="lg" color="neutral" variant="link" class="w-full justify-center" :label="t('auth.useAnotherAccount')" :disabled="!hydrated || props.pending" data-testid="login-another" @click="emit('another')" />
  </div>
</template>

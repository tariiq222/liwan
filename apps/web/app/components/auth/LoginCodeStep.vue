<script setup lang="ts">
import type { LoginChannel, LoginChannels, LoginCodeSent } from '@liwan/contracts'
import { CODE_INPUT_UI, isCompleteCode, normalizeCode, offeredChannels, smsUnavailable } from './loginFlow'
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
  description: t(option === 'sms' ? 'auth.channelSmsHint' : 'auth.channelEmailHint'),
  icon: option === 'sms' ? 'i-lucide-message-square-text' : 'i-lucide-mail',
  testId: `login-channel-${option}`,
})))
const otherChannel = computed<LoginChannel | null>(() => {
  if (!props.sent || offered.value.length < 2) return null
  return offered.value.find(option => option !== props.sent!.channel) ?? null
})
const sendLabel = computed(() => {
  if (props.sent) return t('auth.resendCode')
  return t(props.channel === 'sms' ? 'auth.sendCodeToSms' : 'auth.sendCodeToEmail')
})
const code = ref('')
const remember = ref(false)
const fieldError = ref<string | null>(null)
// The parent owns `pending` (one request in flight disables everything); this only remembers which button asked,
// so just that button shows the spinner.
const action = ref<'verify' | 'send' | null>(null)
const verifying = computed(() => props.pending && action.value === 'verify')
const sending = computed(() => props.pending && action.value === 'send')
const { seconds, waiting, start } = useResendWait()

// Each answer restarts the wait the server asked for; the countdown is that deadline, never a local guess.
watch(() => props.wait, next => start(next?.seconds ?? 0), { immediate: true })
watch(code, () => { fieldError.value = null })
watch(() => props.pending, (isPending) => {
  if (!isPending) action.value = null
}, { flush: 'sync' })

const pendingFocus = ref(Boolean(props.sent))

function focusCodeInput() {
  if (typeof document === 'undefined' || !pendingFocus.value || !props.sent || props.pending || !hydrated.value) return
  const input = document.getElementById('login-code') as HTMLInputElement | null
  if (!input || input.disabled) return
  input.focus()
  pendingFocus.value = false
}

// Switching channel removes the link that held focus, so it moves to the checked card. Cards that are there
// from the start leave focus alone.
const pendingCardFocus = ref(false)

function focusCheckedChannel() {
  if (typeof document === 'undefined' || !pendingCardFocus.value || props.sent || props.pending || !hydrated.value) return
  const radio = document.querySelector<HTMLButtonElement>('[data-testid="login-channels"] [role="radio"][aria-checked="true"]')
  if (!radio || radio.disabled) return
  radio.focus()
  pendingCardFocus.value = false
}

watch(() => props.sent, (next, previous) => {
  pendingFocus.value = Boolean(next)
  pendingCardFocus.value = !next && Boolean(previous) && offered.value.length > 1
})

watch([pendingCardFocus, () => props.pending, hydrated], async () => {
  if (!pendingCardFocus.value) return
  await nextTick()
  focusCheckedChannel()
}, { flush: 'post' })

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
  action.value = null
  emit('select', option)
}

function send() {
  if (!hydrated.value || props.pending || !props.channel || waiting.value) return
  action.value = 'send'
  emit('send')
}

function submit() {
  if (!hydrated.value || props.pending) return
  const digits = isCompleteCode(code.value) ? normalizeCode(code.value) : null
  fieldError.value = digits ? null : t(code.value.trim() ? 'auth.codeFormat' : 'auth.codeRequired')
  if (digits) {
    action.value = 'verify'
    emit('verify', { code: digits, remember: remember.value })
  }
}
</script>

<template>
  <div class="grid gap-4">
    <UAlert v-if="props.error" role="alert" color="error" variant="subtle" :title="props.error" />

    <URadioGroup
      v-if="!props.sent && offered.length > 1"
      :model-value="props.channel ?? undefined"
      :items="channelItems"
      :legend="t('auth.channelTitle')"
      size="lg"
      variant="card"
      indicator="end"
      data-testid="login-channels"
      :ui="{
        fieldset: 'gap-2',
        legend: 'mb-0 sr-only',
        item: 'w-full items-center rounded-control',
        wrapper: 'text-start',
        description: 'mt-0.5',
      }"
      :disabled="!hydrated || props.pending"
      @update:model-value="choose(String($event))"
    >
      <template #label="{ item, modelValue }">
        <span class="flex items-center gap-2.5" :data-testid="item.testId">
          <UIcon
            :name="item.icon"
            class="size-5 shrink-0"
            :class="item.value === modelValue ? 'text-primary' : 'text-muted'"
            aria-hidden="true"
          />
          <span class="font-semibold text-highlighted">{{ item.label }}</span>
        </span>
      </template>
      <template #description="{ item, modelValue }">
        <span :class="item.value === modelValue ? 'text-toned' : undefined">{{ item.description }}</span>
      </template>
    </URadioGroup>
    <p v-if="smsUnavailable(props.channels)" class="text-sm text-muted">{{ t('auth.smsUnavailable') }}</p>

    <template v-if="props.sent">
      <p class="flex items-center gap-2 text-sm text-muted" data-testid="login-destination">
        <UIcon :name="props.sent.channel === 'sms' ? 'i-lucide-smartphone' : 'i-lucide-mail'" class="size-4 shrink-0" aria-hidden="true" />
        <bdi dir="ltr" class="font-medium text-highlighted">{{ props.sent.destination }}</bdi>
      </p>
      <UForm :state="{ code }" class="liwan-form" novalidate @submit="submit">
        <UFormField :label="t('auth.codeLabel')" name="code" required :error="fieldError ?? undefined" :help="t('auth.verifyHint')" :ui="{ label: 'sr-only' }">
          <UInput
            id="login-code" v-model="code" inputmode="numeric" autocomplete="one-time-code" maxlength="12" dir="ltr" size="xl"
            :ui="CODE_INPUT_UI" class="w-full" data-testid="login-code" :disabled="!hydrated || props.pending"
          />
          <template v-if="fieldError" #error><span role="alert">{{ fieldError }}</span></template>
        </UFormField>
        <UCheckbox
          v-model="remember" size="lg" :label="t('auth.rememberDevice')" :description="t('auth.rememberHint')"
          :disabled="!hydrated || props.pending" data-testid="login-remember"
        />
        <UButton
          type="submit" size="xl" class="w-full justify-center" :label="t('auth.verify')"
          :disabled="!hydrated || props.pending" :loading="verifying"
        />
      </UForm>
    </template>

    <div class="grid justify-items-center gap-1">
      <!-- One polite announcement of the wait: the seconds left, then that a resend is possible. -->
      <p
        v-if="props.sent || waiting" class="text-sm text-muted tabular-nums" role="status" aria-live="polite" aria-atomic="true"
        data-testid="login-resend-wait"
      >
        {{ waiting ? t('auth.resendIn', { seconds }, seconds) : t('auth.resendReady') }}
      </p>
      <UButton
        type="button" size="xl" :class="props.sent ? '' : 'w-full justify-center'"
        :color="props.sent ? 'neutral' : 'primary'" :variant="props.sent ? 'ghost' : 'solid'"
        :label="sendLabel"
        :disabled="!hydrated || props.pending || !props.channel || waiting" :loading="sending"
        data-testid="login-send"
        @click="send"
      />
      <UButton
        v-if="otherChannel"
        type="button"
        color="neutral"
        variant="link"
        :label="t(otherChannel === 'sms' ? 'auth.switchChannelSms' : 'auth.switchChannelEmail')"
        :disabled="!hydrated || props.pending"
        data-testid="login-switch-channel"
        @click="choose(otherChannel)"
      />
      <UButton type="button" color="neutral" variant="link" :label="t('auth.useAnotherAccount')" :disabled="!hydrated || props.pending" data-testid="login-another" @click="emit('another')" />
    </div>
  </div>
</template>

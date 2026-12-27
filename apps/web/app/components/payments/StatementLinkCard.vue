<script setup lang="ts">
import { paymentLinkUrl } from '@/composables/paymentLinks'
import { statementLinkErrorKey, useStatementLink, type StatementLinkAction } from '@/composables/useStatementLink'
import { formatPayDateTime } from '@/composables/paymentPay'
import { ApiError } from '@/composables/useApi'

// The customer's statement link on their record: issue it, copy it to send by hand, replace it or withdraw it. Replacing
// and withdrawing stop the old address at once, so both are confirmed. Staff who may not see the address only withdraw it.
const props = defineProps<{ customerId: number }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { shown, writable, query, write } = useStatementLink(() => props.customerId)

const link = computed(() => query.data.value)
const confirming = ref<Exclude<StatementLinkAction, 'issue'> | null>(null)
const failure = ref<string | null>(null)

function errorText(error: unknown): string {
  const key = statementLinkErrorKey(error)
  if (key) return t(key)
  return error instanceof ApiError ? error.message : t('errors.generic')
}

async function run(action: StatementLinkAction) {
  if (write.isPending.value) return
  failure.value = null
  try {
    await write.mutateAsync(action)
    confirming.value = null
  } catch (error) {
    failure.value = errorText(error)
  }
}

async function copy() {
  if (!link.value?.path) return
  const url = paymentLinkUrl(window.location.origin, link.value.path)
  try {
    await navigator.clipboard.writeText(url)
    toast.add({ title: t('payments.statementLink.copied'), color: 'success' })
  } catch {
    // The browser refused the clipboard: show the address so it can be copied by hand.
    toast.add({ title: t('payments.link.copyFailed'), description: url, color: 'warning', duration: 0 })
  }
}
</script>

<template>
  <SharedRecordSection v-if="shown" variant="panel" :title="t('payments.statementLink.title')" data-testid="statement-link">
    <SharedLoadingSkeleton v-if="query.isLoading.value" />
    <UAlert v-else-if="query.isError.value" role="alert" color="warning" variant="subtle" icon="i-lucide-circle-alert" :title="errorText(query.error.value)" data-testid="statement-link-error" />
    <div v-else-if="link" class="grid gap-3">
      <p class="text-sm text-muted">
        <template v-if="link.issued_at && !link.path">{{ t('payments.statementLink.addressHidden', { date: formatPayDateTime(link.issued_at, locale) }) }}</template>
        <template v-else-if="link.issued_at">{{ t('payments.statementLink.issuedAt', { date: formatPayDateTime(link.issued_at, locale) }) }}</template>
        <template v-else>{{ t('payments.statementLink.none') }}</template>
      </p>
      <div class="flex flex-wrap gap-2">
        <template v-if="link.issued_at">
          <UButton v-if="link.path" type="button" icon="i-lucide-copy" :disabled="!hydrated" :label="t('payments.statementLink.copy')" data-testid="statement-link-copy" @click="copy" />
          <UButton v-if="link.can_issue && writable" type="button" color="neutral" variant="outline" icon="i-lucide-refresh-cw" :disabled="!hydrated || write.isPending.value" :label="t('payments.statementLink.rotate')" data-testid="statement-link-rotate" @click="confirming = 'rotate'" />
          <UButton v-if="writable" type="button" color="neutral" variant="outline" icon="i-lucide-link-2-off" :disabled="!hydrated || write.isPending.value" :label="t('payments.statementLink.revoke')" data-testid="statement-link-revoke" @click="confirming = 'revoke'" />
        </template>
        <UButton v-else-if="link.can_issue && writable" type="button" icon="i-lucide-link" :loading="write.isPending.value" :disabled="!hydrated" :label="t('payments.statementLink.issue')" data-testid="statement-link-issue" @click="run('issue')" />
      </div>
      <SharedInlineConfirm
        v-if="confirming"
        :title="t(`payments.statementLink.${confirming}Confirm`)"
        :description="t('payments.statementLink.stopsAtOnce')"
        :confirm-label="t(`payments.statementLink.${confirming}`)"
        :pending="write.isPending.value"
        @confirm="run(confirming)"
        @cancel="confirming = null"
      />
      <UAlert v-if="failure" role="alert" color="error" variant="subtle" icon="i-lucide-circle-alert" :title="failure" data-testid="statement-link-failure" />
    </div>
  </SharedRecordSection>
</template>

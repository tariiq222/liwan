<script setup lang="ts">
import { formatLiwanDateTime } from '@liwan/ui/app/composables/calendarDate'
import { usePlatformCenterWithdraw } from '../../../composables/usePlatformCenterApi'
import type { PlatformDeletionWithdrawResult } from '../../../../shared/platformCenter'
import { isReinstating, validWithdrawReason, withdrawErrorKey } from './workspaces'

// Withdraws the customer's own deletion request on their behalf. The centre cannot ask for or confirm one, and no read model
// says whether one is open, so the answer says what the request's state is now. The route's id is the owning customer's.
const props = defineProps<{ customerId: string }>()
const emit = defineEmits<{ withdrawn: [] }>()
const { t } = useI18n()
const hydrated = useHydrated()
const withdraw = usePlatformCenterWithdraw()
const open = ref(false)
const reason = ref('')
const busy = ref(false)
const failureKey = ref<string>()
const result = shallowRef<PlatformDeletionWithdrawResult>()
const deletion = computed(() => result.value?.deletion)

function close() { open.value = false; reason.value = ''; failureKey.value = undefined }
async function submit() {
  if (!hydrated.value || busy.value || !validWithdrawReason(reason.value)) return
  busy.value = true
  failureKey.value = undefined
  result.value = undefined
  try {
    result.value = await withdraw(props.customerId, reason.value.trim())
    close()
    emit('withdrawn')
  } catch (cause) { failureKey.value = withdrawErrorKey(cause) } finally { busy.value = false }
}
</script>

<template>
  <SharedRecordSection variant="panel" :title="t('platformCenterWorkspaces.withdraw.title')" :description="t('platformCenterWorkspaces.withdraw.hint')" data-testid="workspace-withdraw">
    <SharedUnsavedChanges :dirty="Boolean(reason.trim())" guard-route-updates />
    <div class="space-y-3">
      <div v-if="result" role="status" class="space-y-1 text-sm" data-testid="withdraw-result">
        <p v-if="!deletion" class="text-highlighted">{{ t('platformCenterWorkspaces.withdraw.noRequest') }}</p>
        <template v-else>
          <p class="font-medium text-highlighted">{{ t('platformCenterWorkspaces.withdraw.state', { state: t(`platformCenterWorkspaces.withdraw.states.${deletion.state}`) }) }}</p>
          <p class="text-muted">{{ t('platformCenterWorkspaces.withdraw.requestedAt', { time: formatLiwanDateTime(deletion.requested_at) }) }}</p>
          <p v-if="deletion.withdrawn_at" class="text-muted">{{ t('platformCenterWorkspaces.withdraw.withdrawnAt', { time: formatLiwanDateTime(deletion.withdrawn_at) }) }}</p>
          <p v-if="deletion.withdrawn_by" class="text-muted">{{ t(`platformCenterWorkspaces.withdraw.withdrawnBy.${deletion.withdrawn_by}`) }}</p>
          <p v-if="isReinstating(deletion)" class="text-muted">{{ t('platformCenterWorkspaces.withdraw.reinstating') }}</p>
          <p v-if="deletion.renewal_outcome" class="text-muted">{{ t(`platformCenterWorkspaces.withdraw.renewal.${deletion.renewal_outcome}`) }}</p>
        </template>
      </div>
      <UAlert v-if="failureKey" color="error" variant="subtle" role="alert" :title="t(failureKey)" />
      <SharedInlineConfirm
        v-if="open"
        color="primary"
        :title="t('platformCenterWorkspaces.withdraw.confirmTitle')"
        :description="t('platformCenterWorkspaces.withdraw.confirmHint')"
        :confirm-label="t('platformCenterWorkspaces.withdraw.action')"
        :pending="busy"
        :disabled="busy || !validWithdrawReason(reason)"
        @confirm="submit"
        @cancel="close"
      >
        <UFormField :label="t('platformCenterWorkspaces.withdraw.reason')" :help="t('platformCenterWorkspaces.withdraw.reasonHelp')" required class="mt-3">
          <UTextarea v-model="reason" :maxlength="1000" :disabled="!hydrated || busy" class="w-full" />
        </UFormField>
      </SharedInlineConfirm>
      <UButton v-else color="neutral" variant="outline" size="sm" icon="i-lucide-rotate-ccw" :disabled="!hydrated" data-testid="withdraw-deletion" @click="open = true">{{ t('platformCenterWorkspaces.withdraw.action') }}</UButton>
    </div>
  </SharedRecordSection>
</template>

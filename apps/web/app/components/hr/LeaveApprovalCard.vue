<script setup lang="ts">
import type { HrLeaveApprovalProcess } from '@liwan/contracts'
import { joinList } from '@/utils/listFormat'
import { saveErrorMessage } from '@/utils/formFeedback'
import { useApprovalSettingsLock } from '@/composables/settings/useApprovalSettingsLock'

// The stages that decide a new leave request, read from the operations process the bridge names. The stages are edited
// in the operations process editor (the route's `href`); a company without a process can create the default one here.
const props = defineProps<{ approval: HrLeaveApprovalProcess }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { locked: supportLocked, reason: supportReason } = useApprovalSettingsLock()
const canManage = computed(() => props.approval.can_manage && !supportLocked.value)
const { mutateAsync: createDefault, isPending } = useCreateDefaultLeaveApprovalProcess()
const archive = useArchiveLeaveApprovalProcess()
const confirming = ref(false)
const confirmingArchive = ref(false)
const failure = ref<unknown>(null)
const message = computed(() => failure.value ? saveErrorMessage(failure.value, t('errors.generic'), t('errors.saveUncertain')) : '')
async function useDefault() {
  if (!hydrated.value || isPending.value || !canManage.value) return
  failure.value = null
  try {
    await createDefault()
    confirming.value = false
  } catch (error) { failure.value = error }
}
async function archiveProcess() {
  if (!hydrated.value || archive.isPending.value || !canManage.value || !props.approval.process) return
  failure.value = null
  try {
    await archive.mutateAsync(props.approval.process.revision)
    confirmingArchive.value = false
  } catch (error) { failure.value = error }
}
</script>

<template>
  <SharedRecordSection
    variant="panel"
    :title="t('hr.leaveApproval.title')"
    :description="supportReason ?? (approval.process ? t('hr.leaveApproval.hint') : t('hr.leaveApproval.directHint'))"
  >
    <template v-if="canManage && !approval.process && !confirming" #actions>
      <UButton type="button" size="sm" color="neutral" variant="outline" icon="i-lucide-plus" :disabled="!hydrated" :label="t('hr.leaveApproval.default')" data-testid="hr-leave-approval-default" @click="confirming = true" />
    </template>
    <UAlert v-if="message" role="alert" color="error" variant="subtle" :title="t('hr.leaveApproval.saveError')" :description="message" />
    <template v-if="approval.process">
      <ol class="space-y-3">
        <SharedSubCard v-for="(step, index) in approval.process.steps" :key="index" as="li" class="min-w-0">
          <h3 class="text-sm font-semibold text-highlighted">{{ t('hr.leaveApproval.stage', { number: index + 1 }) }}: {{ step.name }}</h3>
          <p class="mt-1 truncate text-sm text-muted">{{ step.resolver_label ?? joinList(step.reviewers.map(person => person.name), t) }}</p>
        </SharedSubCard>
      </ol>
      <div v-if="canManage" class="mt-3 flex flex-wrap items-center gap-2">
        <UButton v-if="approval.href" size="sm" color="neutral" variant="outline" icon="i-lucide-pencil" :to="approval.href" :label="t('hr.leaveApproval.edit')" data-testid="hr-leave-approval-edit" />
        <UButton v-if="!confirmingArchive" type="button" size="sm" color="neutral" variant="outline" :disabled="!hydrated" :label="t('hr.leaveApproval.disable')" @click="confirmingArchive = true" />
      </div>
      <SharedInlineConfirm v-if="confirmingArchive" class="mt-3" color="error" :title="t('hr.leaveApproval.disable')" :description="t('hr.leaveApproval.disableHint')" :confirm-label="t('hr.leaveApproval.disable')" :cancel-label="t('hr.leaveApproval.cancel')" :pending="archive.isPending.value" @confirm="archiveProcess" @cancel="confirmingArchive = false" />
    </template>
    <template v-else>
      <p class="text-sm text-muted">{{ t('hr.leaveApproval.empty') }}</p>
      <SharedInlineConfirm v-if="confirming" class="mt-3" color="primary" :title="t('hr.leaveApproval.defaultConfirm')" :description="t('hr.leaveApproval.defaultHint')" :confirm-label="t('hr.leaveApproval.confirm')" :cancel-label="t('hr.leaveApproval.cancel')" :pending="isPending" @confirm="useDefault" @cancel="confirming = false" />
    </template>
  </SharedRecordSection>
</template>

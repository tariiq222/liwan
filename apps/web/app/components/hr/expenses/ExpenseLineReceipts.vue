<script setup lang="ts">
import type { HrExpenseLine } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { ATTACHMENT_ACCEPT, attachmentProblem, fileToBase64 } from '@/utils/attachmentFile'

// The receipts of one claim line: the stored files with a download link, and, while the claim is a draft of the
// claimant (`canWrite`), the upload field and an inline confirmation before a delete. It is the claim's wiring of
// `SharedAttachmentList`; the files themselves are checked again by the server.
const props = defineProps<{ claimId: number; line: HrExpenseLine; canWrite: boolean }>()

const { t } = useI18n()
const { mutateAsync: upload } = useUploadHrExpenseReceipt()
const { mutateAsync: remove } = useDeleteHrExpenseReceipt()
const error = ref('')
const labels = computed(() => ({
  empty: t('hrExpenses.receipts.empty'),
  upload: t('hrExpenses.receipts.upload'),
  help: t('attachments.help'),
  delete: t('attachments.delete'),
  deleteConfirm: t('attachments.deleteConfirm'),
  confirm: t('attachments.confirm'),
  keep: t('attachments.cancel'),
}))

async function uploadFile(file: File) {
  if (!props.canWrite) return
  error.value = ''
  const problem = attachmentProblem(file)
  if (problem) {
    error.value = t(problem === 'type' ? 'hrExpenses.receipts.badType' : `attachments.errors.${problem}`)
    return
  }
  try {
    await upload({ claimId: props.claimId, lineId: props.line.id, body: { name: file.name, mimetype: file.type || undefined, data: await fileToBase64(file) } })
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : t('errors.generic')
  }
}
async function deleteFile(attachmentId: number) {
  if (!props.canWrite) return
  error.value = ''
  try {
    await remove({ claimId: props.claimId, lineId: props.line.id, attachmentId })
  } catch (cause) {
    error.value = cause instanceof ApiError ? cause.message : t('errors.generic')
  }
}
</script>

<template>
  <SharedAttachmentList
    :attachments="props.line.attachments"
    :labels="labels"
    :upload-file="uploadFile"
    :delete-file="deleteFile"
    :accept="ATTACHMENT_ACCEPT"
    :can-write="props.canWrite"
    :error="error"
    :upload-id="`hr-expense-receipt-${props.line.id}`"
    :data-testid="`hr-expense-receipts-${props.line.id}`"
  />
</template>

<script setup lang="ts">
import {
  FinancePostingKindSchema,
  type FinanceApprovalProcessEditorPatch,
  type FinancePostingKind,
} from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import FinanceApprovalProcessForm from '@/components/finance/settings/FinanceApprovalProcessForm.vue'
import {
  useFinanceApprovalProcessBinding,
  useFinanceApprovalProcessEditor,
  useFinanceApprovalResolvers,
  useSaveFinanceApprovalProcessEditor,
} from '@/composables/finance/useFinanceApprovals'

const route = useRoute()
const { t } = useI18n()
const { me } = useMe()
const backTo = '/settings/apps/finance?tab=compliance#approvals'

const parsedKind = computed<FinancePostingKind | null>(() => {
  const result = FinancePostingKindSchema.safeParse(route.params.kind)
  return result.success ? result.data : null
})

const company = computed(() => me.value?.company.id ?? null)
const loadedCompany = ref<number | null>(null)

const binding = useFinanceApprovalProcessBinding(
  () => parsedKind.value ?? 'customer_invoice',
  () => parsedKind.value !== null,
)

const requestedProcessId = computed<number | null>(() => {
  const raw = Array.isArray(route.query.process_id) ? route.query.process_id[0] : route.query.process_id
  const fromQuery = typeof raw === 'string' && /^\d+$/.test(raw) ? Number(raw) : null
  return fromQuery ?? binding.data.value?.process?.id ?? null
})

const editor = useFinanceApprovalProcessEditor(parsedKind, requestedProcessId)
const resolvers = useFinanceApprovalResolvers(parsedKind, () => parsedKind.value !== null)
const saveMutation = useSaveFinanceApprovalProcessEditor()

watch(editor.data, (value) => {
  if (value && company.value !== null) loadedCompany.value = company.value
}, { immediate: true })

const pageError = computed(() => {
  if (!parsedKind.value) return new ApiError(404, 'not_found', t('errors.generic'))
  return binding.error.value ?? editor.error.value ?? null
})

const loading = computed(() => binding.isPending.value || (requestedProcessId.value !== null && editor.isPending.value))

const title = computed(() => parsedKind.value
  ? t('finance.settings.approvals.editor.title', { kind: t(`finance.settings.approvals.kinds.${parsedKind.value}`) })
  : t('finance.settings.approvals.title'))

async function refresh() {
  const result = await editor.refetch({ throwOnError: true })
  if (!result.data) throw new Error('Approval process unavailable')
  if (company.value !== null) loadedCompany.value = company.value
  return result.data
}

async function save(body: FinanceApprovalProcessEditorPatch) {
  if (!parsedKind.value) throw new ApiError(404, 'not_found', t('errors.generic'))
  if (loadedCompany.value === null || loadedCompany.value !== company.value) {
    throw new ApiError(409, 'conflict', t('finance.settings.approvals.editor.errors.conflict'))
  }
  return await saveMutation.mutateAsync({ kind: parsedKind.value, body })
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="title" :back-to="backTo" />
    <SharedPageState
      empty-icon="i-lucide-list-checks"
      :loading="loading"
      :error="pageError"
      :empty="!loading && !pageError && !editor.data.value"
      :empty-text="t('finance.settings.approvals.editor.empty')"
      @retry="() => { void binding.refetch(); void editor.refetch() }"
    >
      <FinanceApprovalProcessForm
        v-if="parsedKind && editor.data.value"
        :key="editor.data.value.id"
        :process="editor.data.value"
        :kind="parsedKind"
        :resolvers="resolvers.data.value?.items ?? []"
        :back-to="backTo"
        :save="save"
        :refresh="refresh"
        @saved="navigateTo(backTo)"
      />
    </SharedPageState>
  </SharedPageContainer>
</template>

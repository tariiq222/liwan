<script setup lang="ts">
import { useQuery, useQueryClient } from '@tanstack/vue-query'
import { TelephonyBreakReasonDeleteSchema, TelephonyBreakReasonListSchema, TelephonyBreakReasonSchema, type TelephonyBreakReason } from '@liwan/contracts'
import { ApiError } from '@/composables/useApi'
import { TELEPHONY_BREAK_REASONS_KEY } from '@/composables/telephony/queuePresentation'

/*
 * The break reasons an agent picks from when going on break: rename, reorder by number, archive and restore, add, and
 * delete after an inline confirmation.
 * One list per database: the server refuses (403) a manager outside the root company, and the card then turns
 * read-only and says who may change it.
 */
const SEQUENCE_STEP = 10

const props = defineProps<{ id: string; canEdit: boolean }>()
const { t } = useI18n()
const { $api } = useApi()
const hydrated = useHydrated()
const queryClient = useQueryClient()

const reasons = useQuery({
  queryKey: TELEPHONY_BREAK_REASONS_KEY,
  queryFn: ({ signal }) => $api('/api/v1/telephony/break-reasons', { schema: TelephonyBreakReasonListSchema, signal }),
})
const rows = computed(() => [...(reasons.data.value?.items ?? [])].sort((a, b) => a.sequence - b.sequence || a.id - b.id))

const newName = ref('')
const adding = ref(false)
const savingId = ref<number | null>(null)
const confirmingId = ref<number | null>(null)
const failure = ref('')
const denied = ref(false)
const busy = computed(() => adding.value || savingId.value !== null)
const editable = computed(() => props.canEdit && !denied.value)
const locked = computed(() => !hydrated.value || !editable.value || busy.value)

function fail(error: unknown) {
  if (error instanceof ApiError && error.status === 403) {
    denied.value = true
    failure.value = t('telephony.breakReason.forbidden')
  } else {
    failure.value = error instanceof ApiError ? error.message : t('errors.generic')
  }
}

function store(reason: TelephonyBreakReason) {
  const items = reasons.data.value?.items ?? []
  const next = items.some(item => item.id === reason.id) ? items.map(item => (item.id === reason.id ? reason : item)) : [...items, reason]
  queryClient.setQueryData(TELEPHONY_BREAK_REASONS_KEY, { items: next, total: next.length })
}

async function update(reason: TelephonyBreakReason, body: Partial<Pick<TelephonyBreakReason, 'name' | 'active' | 'sequence'>>) {
  if (locked.value) return
  failure.value = ''
  savingId.value = reason.id
  try {
    store(await $api(`/api/v1/telephony/break-reasons/${reason.id}`, { method: 'PATCH', body, schema: TelephonyBreakReasonSchema }))
  } catch (error) {
    fail(error)
  } finally {
    savingId.value = null
  }
}

function setSequence(reason: TelephonyBreakReason, value: number | null | undefined) {
  if (typeof value !== 'number' || !Number.isInteger(value) || value === reason.sequence) return
  void update(reason, { sequence: value })
}

async function remove(reason: TelephonyBreakReason) {
  if (locked.value) return
  failure.value = ''
  savingId.value = reason.id
  try {
    await $api(`/api/v1/telephony/break-reasons/${reason.id}`, { method: 'DELETE', schema: TelephonyBreakReasonDeleteSchema })
    const items = (reasons.data.value?.items ?? []).filter(item => item.id !== reason.id)
    queryClient.setQueryData(TELEPHONY_BREAK_REASONS_KEY, { items, total: items.length })
    confirmingId.value = null
  } catch (error) {
    fail(error)
  } finally {
    savingId.value = null
  }
}

async function add() {
  const name = newName.value.trim()
  if (locked.value || !name) return
  failure.value = ''
  adding.value = true
  try {
    const sequence = Math.max(0, ...rows.value.map(row => row.sequence)) + SEQUENCE_STEP
    store(await $api('/api/v1/telephony/break-reasons', { method: 'POST', body: { name, sequence }, schema: TelephonyBreakReasonSchema }))
    newName.value = ''
  } catch (error) {
    fail(error)
  } finally {
    adding.value = false
  }
}
</script>

<template>
  <SharedSettingsList
    :id="id"
    data-testid="telephony-break-reasons-card"
    :title="t('telephony.settings.breakReasons')"
    :description="t('telephony.settings.breakReasonsHint')"
    :can-edit="editable"
    :message="failure"
    :empty="!rows.length"
    :loading="reasons.isLoading.value"
    :error="reasons.data.value ? undefined : reasons.error.value ?? undefined"
    :adding="adding"
    :add-disabled="busy || !newName.trim()"
    @add="add"
    @retry="reasons.refetch"
  >
    <template v-for="reason in rows" :key="reason.id">
      <SharedSettingsListRow
        :name="reason.name"
        :active="reason.active"
        :can-edit="editable"
        :busy="busy"
        :maxlength="60"
        :data-testid="`telephony-break-reason-${reason.id}`"
        @rename="name => update(reason, { name })"
        @toggle="active => update(reason, { active })"
      >
        <UInputNumber
          class="w-28"
          :model-value="reason.sequence"
          :aria-label="t('telephony.breakReason.sequence')"
          :disabled="locked || !reason.active"
          @update:model-value="setSequence(reason, $event)"
        />
        <UButton
          v-if="editable"
          type="button"
          size="sm"
          color="error"
          variant="ghost"
          icon="i-lucide-trash-2"
          :aria-label="t('telephony.breakReason.delete', { name: reason.name })"
          :disabled="locked"
          :data-testid="`telephony-break-reason-delete-${reason.id}`"
          @click="confirmingId = reason.id"
        />
      </SharedSettingsListRow>
      <li v-if="editable && confirmingId === reason.id">
        <SharedInlineConfirm
          :title="t('telephony.breakReason.deleteTitle', { name: reason.name })"
          :description="t('telephony.breakReason.deleteDescription')"
          :confirm-label="t('telephony.breakReason.deleteConfirm')"
          :pending="savingId === reason.id"
          @confirm="remove(reason)"
          @cancel="confirmingId = null"
        />
      </li>
    </template>
    <template #add>
      <UInput
        v-model="newName"
        class="min-w-40 flex-1"
        maxlength="60"
        :placeholder="t('telephony.breakReason.namePlaceholder')"
        :aria-label="t('telephony.breakReason.name')"
        :disabled="locked"
        data-testid="telephony-break-reason-name"
      />
    </template>
  </SharedSettingsList>
</template>

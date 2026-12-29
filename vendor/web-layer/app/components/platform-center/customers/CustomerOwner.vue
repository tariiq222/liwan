<script setup lang="ts">
import { useMutation, useQueryClient } from '@tanstack/vue-query'
import { CustomerPatchSchema, CustomerSchema, type Customer, type PersonRef } from '@liwan/contracts'

const props = defineProps<{ customer: Customer }>()
const emit = defineEmits<{ saved: [customer: Customer] }>()
const { t } = useI18n()
const { can } = useAccess()
const { $api } = useApi()
const queryClient = useQueryClient()
const hydrated = useHydrated()
const supported = 'owner' in CustomerSchema.shape && CustomerPatchSchema.safeParse({ owner_id: null }).success
const owner = computed(() => supported ? (props.customer as Customer & { owner: PersonRef | null }).owner : null)
const mayEdit = computed(() => supported && can('customers.manage'))
const editing = ref(false)
const chosen = ref<number | null>(null)
const dirty = computed(() => editing.value && chosen.value !== (owner.value?.user_id ?? null))
const mutation = useMutation({
  mutationFn: async () => {
    if (!mayEdit.value) throw new Error(t('platformCenterCustomers.ownerUnavailable'))
    const body = CustomerPatchSchema.parse({ owner_id: chosen.value })
    const saved = await $api(`/api/v1/customers/${props.customer.id}`, { method: 'PATCH', body, schema: CustomerSchema })
    if (saved.id !== props.customer.id) throw new Error(t('platformCenterCustomers.sourceMismatch'))
    return saved
  },
  onSuccess: async saved => {
    editing.value = false
    if (!mayEdit.value) return
    emit('saved', saved)
    await Promise.all([
      queryClient.invalidateQueries({ queryKey: ['platform-center', 'customers'] }),
      queryClient.invalidateQueries({ queryKey: ['platform-customer-journey', saved.id] }),
      queryClient.invalidateQueries({ queryKey: ['customers'] }),
    ])
  },
})
watch(mayEdit, value => { if (!value) editing.value = false })
function begin() { chosen.value = owner.value?.user_id ?? null; mutation.reset(); editing.value = true }
function choose(value: number | number[] | null) { chosen.value = typeof value === 'number' ? value : null }
</script>

<template>
  <div class="space-y-2">
    <div class="flex flex-wrap items-center gap-2"><span class="text-muted">{{ t('platformCenterCustomers.owner') }}</span><span>{{ owner?.name ?? t(supported ? 'platformCenterCustomers.unassigned' : 'platformCenterCustomers.unknown') }}</span><UButton v-if="mayEdit && !editing" size="sm" color="neutral" variant="ghost" :label="t('platformCenterCustomers.changeOwner')" :disabled="!hydrated" @click="begin" /></div>
    <form v-if="mayEdit && editing" class="flex flex-wrap items-center gap-2" @submit.prevent="mutation.mutate()">
      <SharedUnsavedChanges :dirty="dirty" guard-route-updates />
      <SharedPersonPicker :model-value="chosen" value-key="user_id" :known="owner ? [{ id: owner.user_id, name: owner.name }] : []" :placeholder="t('platformCenterCustomers.owner')" :aria-label="t('platformCenterCustomers.owner')" :disabled="!hydrated || mutation.isPending.value" @update:model-value="choose" />
      <UButton type="submit" :label="t('platformCenterCustomers.save')" :loading="mutation.isPending.value" :disabled="!hydrated || !dirty" />
      <UButton color="neutral" variant="ghost" :label="t('platformCenterCustomers.cancel')" :disabled="mutation.isPending.value" @click="editing = false" />
      <SharedErrorState v-if="mutation.error.value" :error="mutation.error.value" @retry="mutation.mutate()" />
    </form>
  </div>
</template>

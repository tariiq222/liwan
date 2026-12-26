<script setup lang="ts">
// A workspace with no commercial customer has no customer page: the operations list narrowed to it operates it.
const props = defineProps<{ tenantId: string }>()
const tenantId = toRef(props, 'tenantId')
const { data: tenant, error, pending, refresh } = useVendorTenant(tenantId)
const progress = useWorkspaceProvisioning(tenantId, () => tenant.value?.status !== 'deleted')
const dirty = ref(false)
</script>

<template>
  <!-- The status filter and the pages leave these panels mounted, so only another workspace or route loses the input. -->
  <SharedUnsavedChanges :dirty="dirty" guard-route-updates :ignore-query-keys="['status', 'page']" />
  <SharedPageState :loading="pending && !tenant" :error="error" @retry="refresh">
    <div v-if="tenant" class="space-y-(--liwan-gap-section)" data-testid="unowned-workspace">
      <VendorTenantProperties :tenant="tenant" :progress="progress" />
      <VendorWorkspacePanel :tenant="tenant" :progress="progress" />
      <VendorTenantOperationsPanel v-model:dirty="dirty" :tenant-id="tenantId" />
    </div>
  </SharedPageState>
</template>

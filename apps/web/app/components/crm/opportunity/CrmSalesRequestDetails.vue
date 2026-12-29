<script setup lang="ts">
import type { CrmSalesRequest } from '@liwan/contracts'

defineProps<{ request: CrmSalesRequest }>()
const { t } = useI18n()
</script>

<template>
  <div class="grid gap-4" data-testid="crm-sales-request-details">
    <section v-if="request.kind === 'quote'" class="grid gap-2">
      <h3 class="text-sm font-semibold text-highlighted">{{ t('crm.salesRequest.quote') }}</h3>
      <dl class="divide-y divide-default">
        <SharedPropertyRow :label="t('crm.salesRequest.company')" :value="request.company ?? ''" />
        <SharedPropertyRow :label="t('crm.salesRequest.activity')" :value="request.activity ?? ''" />
        <SharedPropertyRow :label="t('crm.salesRequest.contact')" :value="t(`crm.salesRequest.${request.contact}`)" />
        <template v-if="request.contact === 'alternate'">
          <SharedPropertyRow :label="t('crm.salesRequest.name')" :value="request.contact_name ?? ''" />
          <SharedPropertyRow v-if="request.contact_mobile" :label="t('crm.salesRequest.mobile')"><a :href="`tel:${request.contact_mobile}`" class="text-primary hover:underline"><bdi dir="ltr">{{ request.contact_mobile }}</bdi></a></SharedPropertyRow>
        </template>
      </dl>
      <p v-if="request.contact === 'alternate'" class="text-sm text-muted">{{ t('crm.salesRequest.alternateHint') }}</p>
    </section>
    <section class="grid gap-2">
      <h3 class="text-sm font-semibold text-highlighted">{{ t('crm.salesRequest.registration') }}</h3>
      <dl class="divide-y divide-default">
        <SharedPropertyRow :label="t('crm.salesRequest.name')" :value="request.registration_name" />
        <SharedPropertyRow :label="t('crm.salesRequest.registrationCompany')" :value="request.registration_company" />
        <SharedPropertyRow :label="t('crm.salesRequest.email')"><bdi dir="ltr">{{ request.registration_email }}</bdi></SharedPropertyRow>
        <SharedPropertyRow v-if="request.registration_phone" :label="t('crm.salesRequest.mobile')"><a :href="`tel:${request.registration_phone}`" class="text-primary hover:underline"><bdi dir="ltr">{{ request.registration_phone }}</bdi></a></SharedPropertyRow>
      </dl>
    </section>
  </div>
</template>

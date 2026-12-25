<script setup lang="ts">
import type { PaymentCompanyContact } from '@liwan/contracts'

// How a payer reaches the company that issued what they pay: its phone and email, or nothing when it has neither.
const props = defineProps<{ contact: PaymentCompanyContact }>()
const { t } = useI18n()
</script>

<template>
  <SharedSubCard v-if="props.contact.phone || props.contact.email" tone="tinted" class="grid gap-2 text-sm" data-testid="pay-company-contact">
    <p class="font-medium text-highlighted">{{ t('payments.pay.contactTitle') }}</p>
    <div class="flex flex-wrap items-center gap-x-4 gap-y-2">
      <a v-if="props.contact.phone" :href="`tel:${props.contact.phone}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="pay-company-phone">
        <UIcon name="i-lucide-phone" class="size-4 shrink-0" aria-hidden="true" />
        <bdi dir="ltr" class="tabular-nums">{{ props.contact.phone }}</bdi>
      </a>
      <a v-if="props.contact.email" :href="`mailto:${props.contact.email}`" class="inline-flex items-center gap-1.5 text-primary hover:underline" data-testid="pay-company-email">
        <UIcon name="i-lucide-mail" class="size-4 shrink-0" aria-hidden="true" />
        <bdi dir="ltr">{{ props.contact.email }}</bdi>
      </a>
    </div>
  </SharedSubCard>
</template>

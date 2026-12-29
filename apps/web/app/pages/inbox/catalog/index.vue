<script setup lang="ts">
import InboxCatalogsSection from '@/components/inbox/InboxCatalogsSection.vue'
import { useInboxWhatsAppWritable } from '@/composables/inbox/inboxFeatures'

// The WhatsApp product catalog of the company: connect one, see its sync status, and open it to manage its items.
const { t } = useI18n()
const hydrated = useHydrated()
const { can } = useAccess()
const whatsappWritable = useInboxWhatsAppWritable()
</script>

<template>
  <SharedRecordPage :title="t('inbox.catalog.title')">
    <template v-if="whatsappWritable && can('inbox.catalog.manage')" #actions>
      <UButton to="/inbox/catalog/new" icon="i-lucide-plus" :disabled="!hydrated" :label="t('inbox.catalog.connect.title')" data-testid="inbox-catalog-connect" />
    </template>
    <InboxCatalogsSection />
  </SharedRecordPage>
</template>

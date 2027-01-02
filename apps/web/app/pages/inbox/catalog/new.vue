<script setup lang="ts">
import InboxChannelOffNotice from '@/components/inbox/InboxChannelOffNotice.vue'
import InboxCatalogConnectForm from '@/components/inbox/InboxCatalogConnectForm.vue'
import InboxCatalogsSection from '@/components/inbox/InboxCatalogsSection.vue'
import { useInboxChannelKindOff } from '@/composables/inbox/inboxFeatures'

// Connect a catalog: the route-backed create panel over the catalogs list.
const { t } = useI18n()
const { can } = useAccess()
const moduleOff = useInboxChannelKindOff(() => 'whatsapp')
const backTo = '/inbox/catalog'
</script>

<template>
  <SharedRecordPage :title="t('inbox.catalog.title')" hide-header><InboxCatalogsSection /></SharedRecordPage>
  <SharedActionModal size="md" :title="t('inbox.catalog.connect.title')" :description="t('inbox.catalog.connect.hint')" :back-to="backTo">
    <SharedForbiddenState v-if="!can('inbox.catalog.manage')" />
    <InboxChannelOffNotice v-else-if="moduleOff" kind="whatsapp" />
    <InboxCatalogConnectForm v-else :back-to="backTo" @saved="catalog => navigateTo(`${backTo}/${catalog.id}`, { replace: true })" />
  </SharedActionModal>
</template>

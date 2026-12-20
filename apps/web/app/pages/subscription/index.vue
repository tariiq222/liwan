<script setup lang="ts">
// The overview is a component so the request panel (`/subscription/requests/new`) can open over the same page on a direct link.
definePageMeta({ middleware: 'customer-commercial' })
</script>
<template>
  <SharedSettingsPage>
    <SubscriptionOverview />
  </SharedSettingsPage>
</template>

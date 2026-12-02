<script setup lang="ts">
// The personal task list moved into «أعمالي» (owner decision 2026-11-21): one workspace with «بانتظاري» and «المهام»
// instead of two pages both called «مهامي». The record routes stay here (/my-tasks/{id}, /new, /{id}/edit) so saved
// links keep working; this page forwards during SSR and on the client to `/work?view=tasks`, mapping legacy
// `?view=cards` to `?layout=cards` while keeping all other query parameters.
const route = useRoute()
const { view, layout, ...rest } = route.query
const nextLayout = layout ?? (view === 'cards' ? 'cards' : undefined)
await navigateTo(
  { path: '/work', query: { ...rest, view: 'tasks', ...(nextLayout ? { layout: nextLayout } : {}) }, hash: route.hash },
  { replace: true },
)
</script>

<template>
  <SharedPageContainer>
    <SharedPageState :loading="true" />
  </SharedPageContainer>
</template>

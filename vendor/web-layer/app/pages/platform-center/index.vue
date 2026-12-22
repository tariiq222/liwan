<script setup lang="ts">
import AttentionList from '../../components/platform-center/health/AttentionList.vue'
import HealthOverview from '../../components/platform-center/health/HealthOverview.vue'

const { t } = useI18n()
const { can } = useAccess()
// Either capability opens the page; a section is mounted, and so asks for its data, only with its own.
const canReadHealth = computed(() => can('platform_center.health.read'))
const canReadWorkspaces = computed(() => can('platform_center.workspaces.read'))
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('platformCenter.nav.health')" />
    <SharedForbiddenState v-if="!canReadHealth && !canReadWorkspaces" />
    <AttentionList v-if="canReadWorkspaces" />
    <HealthOverview v-if="canReadHealth" :can-open-lists="canReadWorkspaces" />
  </SharedPageContainer>
</template>

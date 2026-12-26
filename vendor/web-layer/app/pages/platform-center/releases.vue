<script setup lang="ts">
import CatalogVersions from '../../components/platform-center/releases/CatalogVersions.vue'
import HostReleases from '../../components/platform-center/releases/HostReleases.vue'

const route = useRoute()
const router = useRouter()
const { t } = useI18n()
const { can } = useAccess()
const allowed = computed(() => can('platform_center.releases.read'))
// Each of the two lists keeps its own page in the URL.
const hostPage = computed(() => listPageNumber(singleQueryValue(route.query.hosts)))
const catalogPage = computed(() => listPageNumber(singleQueryValue(route.query.page)))
function setPage(key: 'hosts' | 'page', page: number) {
  void router.replace({ query: { ...route.query, [key]: page > 1 ? String(page) : undefined } })
}
</script>

<template>
  <SharedPageContainer>
    <SharedPageHeader :title="t('platformCenter.nav.releases')" :tags="[{ label: t('platformCenter.common.readOnly') }]" />
    <SharedForbiddenState v-if="!allowed" />
    <template v-else>
      <HostReleases :page="hostPage" @update:page="page => setPage('hosts', page)" />
      <CatalogVersions :page="catalogPage" @update:page="page => setPage('page', page)" />
    </template>
  </SharedPageContainer>
</template>

<script setup lang="ts">
/*
 * The settings page shell (DESIGN.md §6): one content container, the page's cards in the default slot, and the one save
 * bar that drives every value card on the page (`useSettingsSave`). It shows save status at rest and actions after edits.
 * A long page (three or more `SharedSettingsSection`s) also shows a sticky in-page section navigation on the end side.
 * When a save fails in a card on a tab that is not open (a tabbed page hides the other tabs' cards), the bar asks the
 * page to reveal it: the id of the part that holds the card, as the route hash, opens its tab and scrolls to it, for every
 * tabbed settings page.
 */
import { nextTick } from 'vue'
import { revealSettingsCard } from '../../../composables/settingsReveal'
import { provideSettingsSave } from '../../../composables/useSettingsSave'
import { provideSettingsNav } from '../../../composables/useSettingsNav'

const route = useRoute()
const router = useRouter()
const reveal = (id: string) => revealSettingsCard(id, {
  doc: document,
  open: async (hash) => { await router.push({ query: route.query, hash }); await nextTick() },
})
provideSettingsSave({ reveal })
const sections = provideSettingsNav()
const { t } = useI18n()
</script>

<template>
  <div class="liwan-settings-layout" data-testid="settings-layout">
    <SharedPageContainer class="liwan-settings-content">
      <div class="liwan-settings-body" :data-nav="sections.length >= 3 ? 'true' : undefined">
        <div class="liwan-settings-main grid min-w-0 gap-(--liwan-gap-section)"><slot /></div>
        <nav v-if="sections.length >= 3" class="liwan-settings-nav" :aria-label="t('app.sectionsNav')" data-testid="settings-section-nav">
          <ul>
            <li v-for="section in sections" :key="section.id"><a :href="`#${section.id}`">{{ section.title }}</a></li>
          </ul>
        </nav>
      </div>
      <SharedSettingsSaveBar />
    </SharedPageContainer>
  </div>
</template>

<script setup lang="ts">
import { useAssistantSheet } from '@/composables/useAssistantSheet'
import { useAttention } from '@/composables/useAttention'
import { WORK_ROWS_LIMIT } from '@/composables/nav/attentionModel'
import { assistantSurface } from '@/modules/surfaces'
import { AI_STARTER_KEYS } from '@/utils/aiSuggestions'
import { canReach } from '@/utils/accessPolicy'

// The Liwan AI banner on home: one slim row with up to three contextual suggestions derived from the person's work
// (and assistant starters when fewer than three exist) that open the Liwan AI sheet ready to execute them — never
// duplicating the record links in «ابدأ بالأهم» directly above (DESIGN.md §3).
const MAX_SUGGESTIONS = 3
const { t } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const assistant = useAssistantSheet()
const surface = computed(() => {
  const declared = assistantSurface()
  return declared && canReach(me.value, declared.capability, declared.to) ? declared : undefined
})
const { rows } = useAttention(() => (surface.value ? 'all' : null), { limit: WORK_ROWS_LIMIT })
const suggestions = computed(() => {
  const seen = new Set<string>()
  const list: Array<{ id: string; label: string; prompt: string }> = []
  for (const row of rows.value) {
    const title = row.label.trim()
    if (!title) continue
    const detail = row.suggestion?.trim()
    const label = t('home.banner.followUpPrompt', { title })
    const prompt = detail ? t('home.banner.followUpDetailPrompt', { title, detail }) : label
    if (seen.has(prompt)) continue
    seen.add(prompt)
    list.push({ id: `row:${row.id}`, label, prompt })
    if (list.length >= MAX_SUGGESTIONS) break
  }
  if (list.length < MAX_SUGGESTIONS) {
    for (const key of AI_STARTER_KEYS) {
      const text = t(`ai.starters.${key}`)
      if (seen.has(text)) continue
      seen.add(text)
      list.push({ id: `starter:${key}`, label: text, prompt: text })
      if (list.length >= MAX_SUGGESTIONS) break
    }
  }
  return list
})
const title = computed(() => (rows.value.length ? t('home.banner.title', { n: rows.value.length }, rows.value.length) : t('home.banner.idle')))

function runSuggestion(prompt: string, event: MouseEvent) {
  const from = typeof HTMLElement !== 'undefined' && event.currentTarget instanceof HTMLElement ? event.currentTarget : null
  assistant.openWithPrompt(prompt, from)
}
</script>

<template>
  <section
    v-if="surface"
    :aria-label="t('ai.home.title')"
    class="flex flex-wrap items-center gap-x-4 gap-y-3 rounded-surface bg-[linear-gradient(110deg,color-mix(in_srgb,var(--liwan-ink)_8%,var(--ui-bg)),color-mix(in_srgb,var(--liwan-ink)_4%,var(--ui-bg))_40%,var(--ui-bg))] px-5 py-4 text-highlighted ring-1 ring-default dark:bg-[linear-gradient(110deg,color-mix(in_srgb,var(--liwan-ink)_7%,var(--ui-bg)),color-mix(in_srgb,var(--liwan-ink)_5%,var(--ui-bg))_55%,color-mix(in_srgb,var(--liwan-ink)_8%,var(--ui-bg)))]"
    data-testid="home-assistant-banner"
  >
    <span class="liwan-app-tile liwan-app-tile-md shrink-0" aria-hidden="true"><UIcon name="i-lucide-sparkles" class="size-4" /></span>
    <div class="min-w-0 flex-1 basis-64">
      <h2 class="text-base font-semibold leading-snug">{{ title }}</h2>
      <ul v-if="suggestions.length" class="mt-2 flex flex-wrap gap-2 text-sm" data-testid="home-assistant-rows">
        <li v-for="item in suggestions" :key="item.id" class="min-w-0" data-testid="home-assistant-row">
          <UButton
            type="button"
            color="neutral"
            variant="soft"
            size="xs"
            icon="i-lucide-sparkles"
            :disabled="!hydrated"
            :label="item.label"
            data-testid="home-assistant-prompt"
            @click="runSuggestion(item.prompt, $event)"
          />
        </li>
      </ul>
    </div>
    <UButton :to="surface.to" class="shrink-0" icon="i-lucide-arrow-left" trailing :ui="{ trailingIcon: 'ltr:rotate-180' }" :label="t('ai.home.ask')" data-testid="home-assistant-ask" />
  </section>
</template>

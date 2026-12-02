<script setup lang="ts">
import HomeSection from '@/components/home/HomeSection.vue'
import type { StartCard } from '@/composables/nav/appStartModel'
import type { AttentionRowWithModule } from '@/composables/nav/attentionModel'

// The body of an application's start page: what needs attention (hidden when nothing does), then the pages and
// create actions the user may start from. Everything comes from the application's manifest.
const props = defineProps<{
  attention: AttentionRowWithModule[]
  attentionPending?: boolean
  attentionFailed?: boolean
  cards: StartCard[]
  creates: StartCard[]
}>()
const emit = defineEmits<{ retryAttention: [] }>()
const { t } = useI18n()
</script>

<template>
  <div class="space-y-2" data-testid="app-start-content">
    <HomeSection v-if="props.attention.length || props.attentionPending || props.attentionFailed" mark="diamond" :title="t('appStart.attention')" data-testid="app-start-attention">
      <ul v-if="props.attention.length" class="flex flex-col gap-2">
        <li v-for="row in props.attention" :key="row.id" class="rounded-card bg-default p-3.5 ring ring-default" data-testid="app-start-attention-row">
          <p class="flex items-center gap-2">
            <span aria-hidden="true" :class="['size-2 shrink-0 rounded-full', row.tone === 'urgent' ? 'bg-warning' : 'bg-primary']" />
            <NuxtLink :to="row.to" class="min-w-0 break-words text-sm font-medium text-highlighted hover:underline focus-visible:ring-2 focus-visible:ring-primary">{{ row.label }}</NuxtLink>
          </p>
          <p v-if="row.caption" class="ms-4 text-xs text-muted">{{ row.caption }}</p>
        </li>
      </ul>
      <div v-else-if="props.attentionPending" class="flex flex-col gap-2" aria-busy="true" data-testid="app-start-attention-loading">
        <USkeleton v-for="i in 2" :key="i" class="h-14 rounded-card" />
      </div>
      <SharedErrorState v-else-if="props.attentionFailed" data-testid="app-start-attention-error" @retry="emit('retryAttention')" />
    </HomeSection>
    <HomeSection v-if="props.cards.length || props.creates.length" mark="diamond" :title="t('appStart.start')" data-testid="app-start-links">
      <div class="liwan-card-grid">
        <SharedLinkCard v-for="card in props.cards" :key="card.id" :to="card.to" :icon="card.icon" :title="t(card.labelKey)" data-testid="app-start-card" />
        <SharedLinkCard v-for="card in props.creates" :key="card.id" :to="card.to" :icon="card.icon" :title="t(card.labelKey)" tone="neutral" data-testid="app-start-create" />
      </div>
    </HomeSection>
  </div>
</template>

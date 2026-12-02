<script setup lang="ts">
import { useLocaleChoice } from '@/composables/useLocaleChoice'

// The head of the public quote page: the tenant's own logo and the company's name above the quotation's title, a compact
// language switcher, and none of LiwanOS's shell. The page draws it first inside its standalone page, which has no header
// slot in its document variant.
const props = defineProps<{ title: string; company: string | null }>()
const { t } = useI18n()
const hydrated = useHydrated()
const { other, choose } = useLocaleChoice()
const { branding } = useBranding()
const company = computed(() => props.company ?? branding.value?.name ?? t('app.productName'))

useHead(() => ({
  title: `${props.title} — ${company.value}`,
}))
</script>

<template>
  <header class="grid gap-2">
    <div class="liwan-print-hide flex justify-end">
      <UButton
        type="button"
        size="sm"
        color="neutral"
        variant="ghost"
        icon="i-lucide-languages"
        :disabled="!hydrated"
        :label="other.name"
        :aria-label="t('nav.language')"
        data-testid="portal-locale-switch"
        @click="choose(other.code)"
      />
    </div>
    <div class="flex flex-col items-center text-center">
      <div v-if="branding?.logo_url" class="mb-3 inline-flex items-center justify-center rounded-inner bg-white p-1.5">
        <img :src="branding.logo_url" :alt="company" class="h-12 w-auto max-w-full object-contain" />
      </div>
      <p class="text-sm text-muted" data-testid="quote-company">{{ company }}</p>
      <h1 class="mt-1 font-display text-xl font-bold text-highlighted" data-testid="quote-title">{{ props.title }}</h1>
    </div>
  </header>
</template>

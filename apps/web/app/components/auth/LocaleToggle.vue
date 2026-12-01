<script setup lang="ts">
import { useLocaleChoice } from '@/composables/useLocaleChoice'

// Compact language switch for standalone pre-workspace, auth, invitation and mobile pages.
// Persists the visitor's choice through `useLocaleChoice()` so it carries across redirects and reloads.
const { other, choose } = useLocaleChoice()
const hydrated = useHydrated()
</script>

<template>
  <UButton
    type="button"
    size="sm"
    color="neutral"
    variant="ghost"
    icon="i-lucide-languages"
    :lang="other.code"
    :disabled="!hydrated"
    data-testid="locale-toggle"
    @click="choose(other.code)"
  >
    {{ other.name }}
  </UButton>
</template>

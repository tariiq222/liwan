<script setup lang="ts">
import type { RuleDraft } from '@/composables/inbox/inboxAutomation'

// What comes after a rule that matched: whether the rules after it are still tried.
const draft = defineModel<RuleDraft>({ required: true })
const props = defineProps<{ disabled: boolean; errors: Readonly<Record<string, string>> }>()
const { t } = useI18n()
</script>

<template>
  <div class="flex flex-col gap-1.5">
    <label class="flex items-start gap-3 text-sm">
      <USwitch v-model="draft.stop" class="mt-0.5" :disabled="props.disabled" data-testid="inbox-rule-stop" />
      <span><span class="block font-medium text-highlighted">{{ t('inbox.automation.rules.stop') }}</span><span class="block text-xs text-muted">{{ t('inbox.automation.rules.stopHint') }}</span></span>
    </label>
    <p v-if="props.errors.stop" class="text-sm text-error" role="alert">{{ props.errors.stop }}</p>
  </div>
</template>

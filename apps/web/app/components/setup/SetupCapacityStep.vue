<script setup lang="ts">
import { isSetupSaas } from '@/composables/setup/useSetupWizard'
import { canRequestChange } from '@/utils/customerCapabilities'
import { changeRequestTo } from '@/utils/subscription'

// Users, storage and branches are agreed with the sales team, so this step shows no quantity or price: a subscription
// manager sends a request, anyone else is told who to ask. Skip and continue stay available in every state.
const props = defineProps<{ busy?: boolean }>()
const emit = defineEmits<{
  done: []
  skip: []
  navigate: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()
const { me } = useMe()
const isSaas = computed(() => me.value !== null && isSetupSaas(me.value.commercial?.mode))
const canRequest = computed(() => canRequestChange(me.value))
</script>

<template>
  <div class="flex flex-col gap-5" data-testid="setup-step-panel-capacity">
    <div class="space-y-1">
      <h3 class="text-base font-semibold text-highlighted">{{ t('setup.steps.capacity.title') }}</h3>
      <p class="text-sm text-muted">{{ t('setup.steps.capacity.purpose') }}</p>
    </div>

    <!-- Non-SaaS mode: no commercial surface at all per Rule R8 -->
    <SharedSubCard v-if="!isSaas" data-testid="setup-capacity-non-saas">
      <div class="flex items-start gap-3">
        <UIcon name="i-lucide-server" class="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
        <div class="space-y-1">
          <p class="text-sm font-semibold text-highlighted">{{ t('setup.capacity.nonSaasTitle') }}</p>
          <p class="text-sm text-muted">{{ t('setup.capacity.nonSaasDescription') }}</p>
        </div>
      </div>
    </SharedSubCard>

    <SharedSubCard v-else data-testid="setup-capacity-sales">
      <div class="flex items-start gap-3">
        <UIcon name="i-lucide-handshake" class="mt-0.5 size-5 shrink-0 text-primary" aria-hidden="true" />
        <div class="space-y-3">
          <p class="text-sm text-muted">{{ t('setup.capacity.salesBody') }}</p>
          <UButton
            v-if="canRequest"
            :to="changeRequestTo({ topic: 'users' })"
            color="neutral"
            variant="outline"
            icon="i-lucide-message-square-plus"
            :label="t('setup.capacity.request')"
            :disabled="!hydrated"
            data-testid="setup-capacity-request"
            @click="emit('navigate')"
          />
          <p v-else class="text-xs text-muted" data-testid="setup-capacity-ask">{{ t('setup.notes.permissionHolder', { holder: t('setup.steps.capacity.holder') }) }}</p>
        </div>
      </div>
    </SharedSubCard>

    <div class="flex flex-wrap items-center justify-end gap-2 border-t border-default pt-4">
      <UButton
        type="button"
        color="neutral"
        variant="outline"
        :label="t('setup.actions.skip')"
        :disabled="!hydrated || Boolean(props.busy)"
        class="pointer-coarse:min-h-11"
        data-testid="setup-capacity-skip"
        @click="emit('skip')"
      />
      <UButton
        type="button"
        :label="t('setup.actions.continue')"
        :loading="props.busy"
        :disabled="!hydrated || Boolean(props.busy)"
        class="pointer-coarse:min-h-11"
        data-testid="setup-capacity-done"
        @click="emit('done')"
      />
    </div>
  </div>
</template>

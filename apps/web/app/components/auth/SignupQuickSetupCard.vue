<script setup lang="ts">
import type { SignupSetupDraft } from '@/utils/subscription'
import { normalizeQuickSetupDraft, parseQuickSetupEmails } from './quickSetup'

// Optional founder quick-setup card shown during workspace provisioning and collapsible on founder invite acceptance.
// Emits `touched` on first user interaction and keeps the emitted `SignupSetupDraft` trimmed and schema-clean.
const props = withDefaults(defineProps<{
  modelValue: SignupSetupDraft
  disabled?: boolean
  saving?: boolean
  saved?: boolean
}>(), {
  disabled: false,
  saving: false,
  saved: false,
})

const emit = defineEmits<{
  'update:modelValue': [value: SignupSetupDraft]
  touched: []
}>()

const { t } = useI18n()
const hydrated = useHydrated()

const companyRegistry = ref(props.modelValue.company_registry ?? '')
const vat = ref(props.modelValue.vat ?? '')
const city = ref(props.modelValue.city ?? '')
const website = ref(props.modelValue.website ?? '')
const teamEmailsText = ref((props.modelValue.team_emails ?? []).join('\n'))

const parsedEmails = computed(() => parseQuickSetupEmails(teamEmailsText.value))

function emitDraft() {
  emit('touched')
  emit('update:modelValue', normalizeQuickSetupDraft({
    company_registry: companyRegistry.value,
    vat: vat.value,
    city: city.value,
    website: website.value,
    team_emails: parsedEmails.value,
  }))
}
</script>

<template>
  <SharedSubCard tone="tinted" class="grid gap-4 p-4" data-testid="signup-quick-setup-card">
    <div class="flex items-start justify-between gap-2">
      <div class="grid gap-0.5">
        <h2 class="text-sm font-semibold text-highlighted">{{ t('signup.quickSetup.title') }}</h2>
        <p class="text-xs text-muted">{{ t('signup.quickSetup.subtitle') }}</p>
      </div>
      <span v-if="saving" role="status" class="shrink-0 text-xs text-muted">{{ t('signup.quickSetup.saving') }}</span>
      <span v-else-if="saved" role="status" class="inline-flex shrink-0 items-center gap-1 text-xs font-medium text-success">
        <UIcon name="i-lucide-check" class="size-3.5" aria-hidden="true" />
        <span>{{ t('signup.quickSetup.saved') }}</span>
      </span>
    </div>

    <div class="grid gap-3">
      <UFormField :label="t('signup.quickSetup.companyRegistry')" name="quick_company_registry">
        <UInput
          v-model="companyRegistry"
          dir="ltr"
          inputmode="numeric"
          maxlength="64"
          :placeholder="t('signup.quickSetup.companyRegistryPlaceholder')"
          class="w-full text-start"
          :disabled="!hydrated || disabled"
          data-testid="quick-setup-registry"
          @update:model-value="emitDraft"
        />
      </UFormField>

      <UFormField :label="t('signup.quickSetup.vat')" name="quick_vat">
        <UInput
          v-model="vat"
          dir="ltr"
          inputmode="numeric"
          maxlength="32"
          :placeholder="t('signup.quickSetup.vatPlaceholder')"
          class="w-full text-start"
          :disabled="!hydrated || disabled"
          data-testid="quick-setup-vat"
          @update:model-value="emitDraft"
        />
      </UFormField>

      <UFormField :label="t('signup.quickSetup.city')" name="quick_city">
        <UInput
          v-model="city"
          maxlength="120"
          :placeholder="t('signup.quickSetup.cityPlaceholder')"
          class="w-full"
          :disabled="!hydrated || disabled"
          data-testid="quick-setup-city"
          @update:model-value="emitDraft"
        />
      </UFormField>

      <UFormField :label="t('signup.quickSetup.website')" name="quick_website">
        <UInput
          v-model="website"
          type="url"
          dir="ltr"
          maxlength="200"
          :placeholder="t('signup.quickSetup.websitePlaceholder')"
          class="w-full text-start"
          :disabled="!hydrated || disabled"
          data-testid="quick-setup-website"
          @update:model-value="emitDraft"
        />
      </UFormField>

      <UFormField :label="t('signup.quickSetup.teamEmails')" name="quick_team_emails" :help="t('signup.quickSetup.teamEmailsHelp')">
        <UTextarea
          v-model="teamEmailsText"
          dir="ltr"
          :rows="2"
          :placeholder="t('signup.quickSetup.teamEmailsPlaceholder')"
          class="w-full text-start"
          :disabled="!hydrated || disabled"
          data-testid="quick-setup-team-emails"
          @update:model-value="emitDraft"
        />
      </UFormField>
    </div>
  </SharedSubCard>
</template>

<script setup lang="ts">
import PasswordForm from '@/components/account/PasswordForm.vue'
import RememberedDevicesSection from '@/components/account/RememberedDevicesSection.vue'

import type { AppearanceMode, FontSize } from '@/utils/appearance'
import { useLocaleChoice } from '@/composables/useLocaleChoice'
import { useSignOut } from '@/composables/useSignOut'

// Personal preferences keep their existing persistence and session cleanup.
// Mode and size are saved per user on the server (useAppearance); the language is a cookie.
const signOut = useSignOut()
const { t, locale } = useI18n()
const toast = useToast()
const { mode, fontSize, setMode, setFontSize } = useAppearance()
const { languages, choose: chooseLanguage } = useLocaleChoice()
const modes: AppearanceMode[] = ['light', 'dark']
const sizes: FontSize[] = ['small', 'medium', 'large']
const modeIcons: Record<AppearanceMode, string> = { light: 'i-lucide-sun', dark: 'i-lucide-moon' }
const languageItems = computed(() => languages.map(language => ({ value: language.code, label: language.name })))
const appearanceItems = computed(() => modes.map(value => ({ value, label: t(`settings.appearance.${value}`), icon: modeIcons[value] })))
const fontSizeItems = computed(() => sizes.map(value => ({ value, label: t(`settings.appearance.${value}`) })))

const { me } = useMe()
const hydrated = useHydrated()

async function logout() {
  if (!(await signOut())) toast.add({ title: t('account.logoutFailed'), color: 'error' })
}
</script>

<template>
  <SharedSettingsPage>
    <SharedPageHeader :title="t('account.settings')" :description="t('account.settingsDescription')" icon="i-lucide-settings-2" back-to="/account" :back-label="t('nav.account')" />
    <SharedRecordSection v-if="me" variant="panel" :title="t('account.identity')" data-testid="account-identity-card">
      <dl class="grid gap-(--liwan-gap-card) sm:grid-cols-2 lg:grid-cols-4">
        <div class="flex min-w-0 flex-col items-start gap-1.5">
          <dt class="text-xs font-medium text-muted">{{ t('account.name') }}</dt>
          <dd class="min-w-0 max-w-full truncate text-sm font-medium text-highlighted">{{ me.name }}</dd>
        </div>
        <div class="flex min-w-0 flex-col items-start gap-1.5">
          <dt class="text-xs font-medium text-muted">{{ t('auth.username') }}</dt>
          <dd class="min-w-0 max-w-full truncate text-sm font-medium text-highlighted"><bdi dir="ltr">{{ me.login }}</bdi></dd>
        </div>
        <div class="flex min-w-0 flex-col items-start gap-1.5">
          <dt class="text-xs font-medium text-muted">{{ t('account.mobile') }}</dt>
          <dd class="flex min-w-0 max-w-full flex-col items-start gap-2">
            <bdi v-if="me.mobile" dir="ltr" class="max-w-full truncate text-sm font-medium text-highlighted">{{ me.mobile }}</bdi>
            <span v-else class="text-sm text-muted">{{ t('account.noMobile') }}</span>
            <UButton to="/account/mobile" color="neutral" variant="outline" size="sm" :label="t(me.mobile ? 'account.changeMobile' : 'account.addMobile')" />
          </dd>
        </div>
        <div class="flex min-w-0 flex-col items-start gap-1.5">
          <dt class="text-xs font-medium text-muted">{{ t('account.company') }}</dt>
          <dd class="min-w-0 max-w-full truncate text-sm font-medium text-highlighted">{{ me.company.name }}</dd>
        </div>
      </dl>
    </SharedRecordSection>
    <SharedRecordSection variant="panel" :title="t('account.preferences')" :description="t('account.preferencesHint')" data-testid="account-preferences-card">
      <template #actions>
        <UBadge color="neutral" variant="soft" icon="i-lucide-check" :label="t('account.autoSaved')" data-testid="preferences-autosaved" />
      </template>
      <div class="grid gap-(--liwan-gap-card) md:grid-cols-3">
        <div class="flex min-w-0 flex-col items-start gap-2">
          <span class="text-sm font-medium">{{ t('nav.language') }}</span>
          <SharedSegmentedControl :model-value="locale" :items="languageItems" :label="t('nav.language')" :disabled="!hydrated" @update:model-value="chooseLanguage($event as 'ar' | 'en')" />
        </div>
        <div class="flex min-w-0 flex-col items-start gap-2">
          <span class="text-sm font-medium">{{ t('settings.appearance.mode') }}</span>
          <SharedSegmentedControl :model-value="mode" :items="appearanceItems" :label="t('settings.appearance.mode')" :disabled="!hydrated" @update:model-value="setMode($event === 'dark' ? 'dark' : 'light')" />
        </div>
        <div class="flex min-w-0 flex-col items-start gap-2">
          <span class="text-sm font-medium">{{ t('settings.appearance.fontSize') }}</span>
          <SharedSegmentedControl :model-value="fontSize" :items="fontSizeItems" :label="t('settings.appearance.fontSize')" :disabled="!hydrated" @update:model-value="setFontSize($event as FontSize)" />
        </div>
      </div>
    </SharedRecordSection>
    <SharedFormSection panel :title="t('account.passwordTitle')"><PasswordForm /></SharedFormSection>
    <RememberedDevicesSection />
    <SharedRecordSection
      variant="panel"
      :title="t('account.sessionTitle')"
      data-testid="account-session-card"
    >
      <div class="flex flex-wrap items-center justify-between gap-3">
        <p class="text-sm text-muted">{{ t('account.sessionHint') }}</p>
        <UButton type="button" color="neutral" variant="outline" size="sm" icon="i-lucide-log-out" :ui="{ leadingIcon: 'rtl:rotate-180' }" :label="t('nav.logout')" :disabled="!hydrated" @click="logout" />
      </div>
    </SharedRecordSection>
  </SharedSettingsPage>
</template>

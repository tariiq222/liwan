<script setup lang="ts">
import type { DropdownMenuItem } from '@nuxt/ui'
import { useQuery } from '@tanstack/vue-query'
import { useAppearance } from '@/composables/useAppearance'
import type { FontSize } from '@/utils/appearance'
import { useLocaleChoice } from '@/composables/useLocaleChoice'
import { useSignOut } from '@/composables/useSignOut'
import { useSwitchCompany } from '@/composables/useSwitchCompany'
import { companySwitching } from '@/utils/companySwitch'
import { personalAction, personalEntries } from '@/composables/nav/personalModel'

// The user at the far end of the top bar: avatar (with the live-connection dot), name, the same caption the menu's card
// shows (the job title once it has loaded, else the first role) and a chevron. The menu is short on purpose: the employee
// card, one row to the /account hub that lists the person's services («حسابي وخدماتي»), a quick leave request (only when
// the account is linked to an employee record and its application offers one), the account settings and password page,
// the appearance, font size and language switches and sign out. Not offered because the product has no support for them:
// a presence status, per-user notification preferences and an automatic (follow the system) appearance. A person who
// belongs to more than one company of the tenant also gets the list of them under the card: the working one is marked,
// another one switches the whole session to it.
const { t, locale } = useI18n()
const { me } = useMe()
const { $api } = useApi()
const { connected } = useBus()
const hydrated = useHydrated()
const toast = useToast()
const signOut = useSignOut()
const switchCompany = useSwitchCompany()
const { mode, fontSize, setMode, setFontSize } = useAppearance()
const { languages, choose } = useLocaleChoice()

const open = ref(false)
const name = computed(() => me.value?.name ?? '')
const initial = computed(() => Array.from(name.value.trim())[0]?.toLocaleUpperCase() ?? '?')
// The first role is the caption until the employee card's job title loads (and for an account with no employee record).
const roleName = computed(() => {
  const role = me.value?.roles?.[0]
  return role ? role.name[locale.value === 'ar' ? 'ar' : 'en'] ?? role.name.ar : undefined
})
const label = computed(() => name.value ? `${t('nav.userMenu.label')}: ${name.value}` : t('nav.userMenu.label'))

// The employee card: the profile entry's own summary (job title and department), loaded after hydration so opening
// the menu does not jump in height once the summary resolves.
const entries = computed(() => personalEntries(me.value))
const profileEntry = computed(() => entries.value.find(entry => entry.section === 'profile' && entry.summary))
const profile = useQuery({
  queryKey: computed(() => [...(profileEntry.value?.summary?.queryKey ?? ['user-menu']), 'user-menu', me.value?.company.id, me.value?.id, locale.value]),
  enabled: computed(() => hydrated.value && !!me.value && !!profileEntry.value),
  queryFn: ({ signal }) => profileEntry.value!.summary!.load((url, options) => $api(url, { ...options, signal }), t),
  staleTime: 5 * 60_000,
})
const employeeCaption = computed(() => profile.data.value?.value ? profile.data.value.caption : undefined)
// One caption for the account button and the menu's card, so the two never name the person differently.
const caption = computed(() => employeeCaption.value || roleName.value)
const linked = computed(() => !!profile.data.value?.value)
const leaveAction = computed(() => {
  const leave = entries.value.find(entry => entry.section === 'leave')
  return leave ? personalAction(leave, me.value) : null
})

const appearanceItems = computed(() => [
  { value: 'light', label: t('nav.userMenu.light'), icon: 'i-lucide-sun' },
  { value: 'dark', label: t('nav.userMenu.dark'), icon: 'i-lucide-moon' },
])
const fontSizeItems = computed(() => [
  { value: 'small', label: t('settings.appearance.small') },
  { value: 'medium', label: t('settings.appearance.medium') },
  { value: 'large', label: t('settings.appearance.large') },
])
const languageItems = computed(() => languages.map(language => ({ value: language.code, label: language.name })))
const keepOpen = (event: Event) => event.preventDefault()

async function leave() {
  if (!(await signOut())) toast.add({ title: t('account.logoutFailed'), color: 'error' })
}

const companies = computed(() => me.value?.companies ?? [])
async function switchTo(companyId: number) {
  try {
    await switchCompany(companyId)
  } catch (cause) {
    toast.add({ title: cause instanceof Error ? cause.message : t('errors.generic'), color: 'error' })
  }
}

const items = computed<DropdownMenuItem[][]>(() => [
  [{ slot: 'employee', onSelect: keepOpen }],
  ...(companies.value.length > 1 ? [[
    { type: 'label' as const, label: t('nav.userMenu.company') },
    // The working company is a checked item: it stays reachable by keyboard and is announced as checked, and selecting it does nothing.
    ...companies.value.map(company => company.id === me.value?.company.id
      ? { type: 'checkbox' as const, label: company.name, icon: 'i-lucide-building-2', checked: true, onSelect: keepOpen }
      : { label: company.name, icon: 'i-lucide-building-2', disabled: companySwitching.value, onSelect: () => { void switchTo(company.id) } }),
  ]] : []),
  [
    { label: t('nav.userMenu.accountServices'), icon: 'i-lucide-layout-grid', to: '/account' },
    ...(linked.value && leaveAction.value ? [{ label: t(leaveAction.value.labelKey), icon: leaveAction.value.icon, to: leaveAction.value.to }] : []),
    { label: t('nav.userMenu.accountPassword'), icon: 'i-lucide-user-round', to: '/account/settings' },
  ],
  [{ slot: 'appearance', onSelect: keepOpen }, { slot: 'fontSize', onSelect: keepOpen }, { slot: 'language', onSelect: keepOpen }],
  // The exit arrow points toward the end side in LTR; the glyph is vertically symmetric, so a half turn mirrors it for RTL.
  [{ label: t('nav.logout'), icon: 'i-lucide-log-out', color: 'error', ui: { itemLeadingIcon: 'rtl:rotate-180' }, onSelect: () => { void leave() } }],
])
</script>

<template>
  <UDropdownMenu
    v-model:open="open"
    :items="items"
    :modal="false"
    :disabled="!hydrated"
    :content="{ align: 'end', sideOffset: 8 }"
    :ui="{ content: 'approved-account-menu min-w-68' }"
    :external-icon="false"
  >
    <button type="button" class="liwan-user" data-testid="account-menu" :disabled="!hydrated" :aria-label="label">
      <span data-slot="avatar">
        <span aria-hidden="true">{{ initial }}</span>
        <span v-if="hydrated" data-slot="status" :data-connected="connected" :title="connected ? t('bus.connected') : t('bus.disconnected')" :aria-label="connected ? t('bus.connected') : t('bus.disconnected')" role="status" />
      </span>
      <span data-slot="copy">
        <span data-slot="name">{{ name }}</span>
        <span v-if="caption" data-slot="caption">{{ caption }}</span>
      </span>
      <UIcon name="i-lucide-chevron-down" data-slot="chevron" aria-hidden="true" />
    </button>
    <template #employee>
      <div class="flex min-w-0 items-center gap-3 py-1" data-testid="user-menu-employee">
        <span class="grid size-10 shrink-0 place-items-center rounded-full bg-(--liwan-ink) text-(--liwan-on-ink) font-semibold" aria-hidden="true">{{ initial }}</span>
        <span class="grid min-w-0">
          <span class="truncate text-sm font-semibold text-highlighted">{{ name }}</span>
          <span v-if="caption" class="truncate text-xs text-muted">{{ caption }}</span>
        </span>
      </div>
    </template>
    <template #appearance>
      <div class="grid w-full gap-1 py-0.5" data-testid="user-menu-appearance">
        <span class="text-start text-xs font-medium text-muted">{{ t('nav.userMenu.appearance') }}</span>
        <SharedSegmentedControl block size="sm" class="w-full" :model-value="mode" :items="appearanceItems" :label="t('nav.userMenu.appearance')" @update:model-value="setMode($event === 'dark' ? 'dark' : 'light')" />
      </div>
    </template>
    <template #fontSize>
      <div class="grid w-full gap-1 py-0.5" data-testid="user-menu-font-size">
        <span class="text-start text-xs font-medium text-muted">{{ t('settings.appearance.fontSize') }}</span>
        <SharedSegmentedControl block size="sm" class="w-full" :model-value="fontSize" :items="fontSizeItems" :label="t('settings.appearance.fontSize')" @update:model-value="setFontSize($event as FontSize)" />
      </div>
    </template>
    <template #language>
      <div class="grid w-full gap-1 py-0.5" data-testid="user-menu-language">
        <span class="text-start text-xs font-medium text-muted">{{ t('nav.language') }}</span>
        <SharedSegmentedControl block size="sm" class="w-full" :model-value="locale" :items="languageItems" :label="t('nav.language')" @update:model-value="choose($event as 'ar' | 'en')" />
      </div>
    </template>
  </UDropdownMenu>
</template>

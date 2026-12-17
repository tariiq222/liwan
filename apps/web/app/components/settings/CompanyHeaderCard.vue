<script setup lang="ts">
import type { CompanyProfile } from '@liwan/contracts'
import { avatarProps } from '@liwan/ui/app/utils/avatarTone'
import { canUseSetup, SETUP_PATH } from '@/composables/setup/setupSteps'

// The company at the top of the company page: logo, name, the registration facts, a reopen link to initial setup for
// root-company administrators, and how much of the profile is filled in (with jump links to every remaining item).
const props = defineProps<{ profile: CompanyProfile }>()
const { t } = useI18n()
const { me } = useMe()
const hydrated = useHydrated()
const missingExpanded = ref(false)
const missingId = useId()
// The VAT number is a fact of the company only while it is registered for VAT.
const facts = computed(() => [props.profile.company_registry, props.profile.vat_registered ? props.profile.vat : null].filter(Boolean).join(' · '))
const avatar = computed(() => ({ ...avatarProps(props.profile.name, props.profile.id), ...(props.profile.logo_url ? { src: props.profile.logo_url } : {}) }))
const percent = computed(() => (props.profile.completeness.total ? Math.round(props.profile.completeness.done / props.profile.completeness.total * 100) : 0))
const canOpenSetup = computed(() => canUseSetup(me.value))

// Mirrors Odoo's `_completeness` fields in `liwan_api/serializers/company_profile.py` so the missing pills match the counter.
const missingItems = computed(() => {
  const { profile } = props
  const items: Array<{ key: string; label: string; href: string }> = []
  if (!profile.name?.trim()) items.push({ key: 'name', label: t('settings.company.name'), href: '#company-name' })
  if (!profile.logo_url) items.push({ key: 'logo', label: t('settings.company.logo'), href: '#profile' })
  if (!profile.address.country) items.push({ key: 'country', label: t('settings.company.country'), href: '#address' })
  if (!profile.company_registry?.trim()) items.push({ key: 'company_registry', label: t('settings.company.registry'), href: '#company-registry' })
  if (profile.vat_registered && !profile.vat?.trim()) items.push({ key: 'vat', label: t('settings.company.vat'), href: '#company-vat' })
  if (!profile.address.street?.trim()) items.push({ key: 'street', label: t('settings.company.street'), href: '#company-street' })
  if (!profile.address.city?.trim()) items.push({ key: 'city', label: t('settings.company.city'), href: '#company-city' })
  if (!profile.address.zip?.trim()) items.push({ key: 'zip', label: t('settings.company.zip'), href: '#company-zip' })
  if (!profile.email?.trim()) items.push({ key: 'email', label: t('settings.company.email'), href: '#company-email' })
  if (!profile.phone?.trim()) items.push({ key: 'phone', label: t('settings.company.phone'), href: '#company-phone' })
  return items
})
</script>

<template>
  <SharedRecordSection variant="panel" data-testid="company-header">
    <div class="flex flex-wrap items-center gap-(--liwan-gap-card)">
      <UAvatar v-bind="avatar" size="xl" />
      <div class="min-w-0 flex-1 space-y-1.5">
        <p class="truncate text-base font-semibold text-highlighted" data-testid="company-header-name">{{ profile.name }}</p>
        <p v-if="facts" class="truncate text-sm text-muted" dir="auto">{{ facts }}</p>
      </div>
      <UButton
        v-if="canOpenSetup"
        :to="SETUP_PATH"
        color="neutral"
        variant="outline"
        icon="i-lucide-list-checks"
        :label="t('setup.reopenEntry')"
        class="pointer-coarse:min-h-11"
        data-testid="company-open-setup"
      />
    </div>
    <div class="mt-4 space-y-2" data-testid="company-completeness">
      <UProgress :model-value="percent" size="sm" :aria-label="t('settings.company.completeness', { done: profile.completeness.done, total: profile.completeness.total })" />
      <p class="text-sm text-muted">{{ t('settings.company.completeness', { done: profile.completeness.done, total: profile.completeness.total }) }}</p>
      <div v-if="missingItems.length" class="space-y-2">
        <button
          type="button"
          class="flex min-h-[44px] w-full items-center justify-between rounded-control border border-default bg-elevated/60 px-3 py-2 text-sm font-medium text-highlighted transition-colors hover:bg-elevated focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary disabled:opacity-50 motion-reduce:transition-none sm:hidden"
          :aria-expanded="missingExpanded"
          :aria-controls="missingId"
          :disabled="!hydrated"
          data-testid="company-completeness-toggle"
          @click="missingExpanded = !missingExpanded"
        >
          <span>{{ missingExpanded ? t('settings.company.hideMissingFields') : t('settings.company.showMissingFields', { count: missingItems.length }, missingItems.length) }}</span>
          <UIcon :name="missingExpanded ? 'i-lucide-chevron-up' : 'i-lucide-chevron-down'" class="size-4 shrink-0" aria-hidden="true" />
        </button>
        <div
          :id="missingId"
          :class="missingExpanded ? 'flex' : 'hidden sm:flex'"
          class="flex-wrap items-center gap-1.5"
          data-testid="company-completeness-missing"
        >
          <span class="hidden text-xs font-medium text-muted sm:inline">{{ t('settings.company.missingFields') }}</span>
          <a
            v-for="item in missingItems"
            :key="item.key"
            :href="item.href"
            class="inline-flex items-center rounded-inner border border-default bg-muted/60 px-2 py-0.5 text-xs font-medium text-toned transition-colors hover:border-accented hover:bg-muted hover:text-highlighted focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-primary motion-reduce:transition-none"
          >
            {{ item.label }}
          </a>
        </div>
      </div>
    </div>
  </SharedRecordSection>
</template>

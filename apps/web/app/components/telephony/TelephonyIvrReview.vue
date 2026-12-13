<script setup lang="ts">
import type { TelephonyIvrConfig, TelephonyIvrDestination, TelephonyIvrFallback, TelephonyPrompt } from '@liwan/contracts'
import type { DestinationItem } from '../../composables/telephony/destinationDraft'
const props = defineProps<{ config: TelephonyIvrConfig; prompts: TelephonyPrompt[]; extensions: DestinationItem[]; queues: DestinationItem[] }>()
const { t } = useI18n()
function destination(value: TelephonyIvrDestination | TelephonyIvrFallback) {
  if (value.type === 'menu') return props.config.menus.find(menu => menu.key === value.menuKey)?.name ?? t('telephony.ivr.unassigned')
  if (value.type === 'extension') return props.extensions.find(item => item.value === String(value.extensionId))?.label ?? t('telephony.ivr.unassigned')
  if (value.type === 'queue') return props.queues.find(item => item.value === String(value.queueId))?.label ?? t('telephony.ivr.unassigned')
  return t('telephony.destination.type.hangup')
}
const type = (value: TelephonyIvrDestination | TelephonyIvrFallback) => value.type === 'menu' ? t('telephony.ivr.submenu') : t(`telephony.destination.type.${value.type}`)
</script>

<template>
  <div class="grid gap-(--liwan-gap-card)">
    <SharedEmptyState v-if="!config.menus.length" icon="i-lucide-phone-forwarded" :title="t('telephony.ivr.emptyActivation')" :description="t('telephony.ivr.directHint')" />
    <SharedSubCard v-for="menu in config.menus" :key="menu.key" class="grid gap-2">
      <div class="flex items-start justify-between gap-2"><h3 class="text-sm font-semibold">{{ menu.name }}</h3><UIcon name="i-lucide-workflow" class="size-4 shrink-0 text-muted" /></div>
      <div class="grid gap-1 text-xs text-muted">
        <p>{{ t('telephony.ivr.reviewPrompt') }}: {{ prompts.find(prompt => prompt.id === menu.promptId)?.name ?? t('telephony.ivr.choosePrompt') }}</p>
        <p>{{ t('telephony.ivr.reviewTiming', { seconds: menu.timeoutSeconds, attempts: menu.attempts }) }}</p>
        <div class="flex flex-wrap items-center gap-1"><span>{{ t('telephony.ivr.boundNumbers') }}:</span><bdi v-for="binding in config.bindings.filter(item => item.menuKey === menu.key)" :key="`${binding.lineId}:${binding.number}`" dir="ltr" class="text-toned">{{ binding.number }}</bdi><span v-if="!config.bindings.some(item => item.menuKey === menu.key)">{{ t('telephony.ivr.innerMenu') }}</span></div>
      </div>
      <ol class="grid gap-2 border-t border-default pt-2">
        <li v-for="option in menu.options" :key="option.digit" class="flex min-w-0 items-center gap-2 text-sm">
          <UBadge color="neutral" variant="outline" :label="option.digit" class="shrink-0 justify-center" />
          <span class="min-w-0 break-words"><span class="text-xs text-muted">{{ type(option.destination) }} · </span>{{ destination(option.destination) }}</span>
        </li>
      </ol>
      <div class="flex min-w-0 items-start gap-2 border-t border-dashed border-default pt-2 text-xs"><UIcon name="i-lucide-corner-down-left" class="size-4 shrink-0 text-muted" /><span class="break-words"><span class="text-muted">{{ t('telephony.ivr.fallback') }}: </span>{{ destination(menu.fallback) }}</span></div>
    </SharedSubCard>
    <p v-if="config.closedPromptId" class="text-xs text-muted">{{ t('telephony.ivr.closedPrompt') }}: {{ prompts.find(prompt => prompt.id === config.closedPromptId)?.name ?? t('telephony.ivr.noPrompt') }}</p>
  </div>
</template>

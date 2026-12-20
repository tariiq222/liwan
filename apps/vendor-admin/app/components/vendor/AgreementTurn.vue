<script setup lang="ts">
import type { Agreement } from '@liwan/commercial-contracts'
import { flowSentence, isOwnTurn } from '@/utils/vendorAgreementFlow'
import { daysSince } from '@/utils/vendorAttention'
import { formatBusinessDate } from '@/utils/vendorTime'
// Under the badge of an agreement: whose turn it is, for what and since when, as the control plane's `flow` says. Nothing when the stage says it all.
const props = defineProps<{ agreement: Agreement; now: Date }>()
const { t } = useI18n(); const { can } = useVendorContext(); const { me } = useAdminSession()
const line = computed(() => {
  const { flow, seller, approval } = props.agreement
  const sentence = flowSentence(flow)
  if (!sentence) return null
  const text = t(`vendor.agreements.flow.${sentence.key}`, { date: flow.on ? formatBusinessDate(flow.on) : '' })
  if (!sentence.step) return text
  const own = isOwnTurn(props.agreement, { id: me.value?.id ?? null, canApprove: can('vendor.deals.approve'), canBill: can('vendor.billing.manage') })
  const who = own ? t('vendor.agreements.flow.turn.you') : t(`vendor.agreements.flow.turn.${flow.turn}`, { name: seller?.display_name ?? '' })
  const days = daysSince(flow.since, props.now)
  const turn = t('vendor.agreements.flow.step', { who, step: text, duration: t('vendor.today.duration', { count: days }, days) })
  return flow.reason === 'approved' && approval ? t('vendor.agreements.flow.approvedThen', { name: approval.by.display_name, turn }) : turn
})
</script>
<template>
  <p v-if="line" class="text-sm text-muted" data-testid="agreement-turn" :data-turn="agreement.flow.turn" :data-next="agreement.flow.next">{{ line }}</p>
</template>

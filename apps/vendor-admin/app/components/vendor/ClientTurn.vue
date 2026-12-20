<script setup lang="ts">
import type { ClientTurn } from '@liwan/commercial-contracts'
import { flowSentence } from '@/utils/vendorAgreementFlow'
import { daysSince } from '@/utils/vendorAttention'
import { formatBusinessDate } from '@/utils/vendorTime'
// A board row's turn, as the control plane's flow answers it: whose it is, for what and since when. The seller is named only when the console may read sellers.
const props = defineProps<{ turn: ClientTurn; seller?: string | null; now: Date }>()
const { t } = useI18n()
// A plain renewal is said by the board's date column, so the turn does not say it twice.
const sentence = computed(() => { const found = flowSentence(props.turn); return found?.key === 'renews' ? null : found })
const text = computed(() => (sentence.value ? t(`vendor.agreements.flow.${sentence.value.key}`, { date: props.turn.on ? formatBusinessDate(props.turn.on) : '' }) : null))
const who = computed(() => (props.turn.mine ? t('vendor.customers.turn.you') : props.turn.turn === 'seller' && props.seller ? t('vendor.customers.turn.sellerNamed', { name: props.seller }) : t(`vendor.customers.turn.${props.turn.turn}`)))
const days = computed(() => daysSince(props.turn.since, props.now))
// A person's step names who holds it; what happens by itself, or nothing, is just said.
const step = computed(() => Boolean(sentence.value?.step))
</script>
<template>
  <div class="grid min-w-0 max-w-52 gap-0.5 whitespace-normal text-sm" data-testid="client-turn" :data-turn="turn.turn" :data-next="turn.next" :data-mine="turn.mine">
    <template v-if="step">
      <span class="font-medium" :class="turn.mine ? 'text-highlighted' : ''">{{ who }}</span>
      <span class="text-muted">{{ text }} · {{ t('vendor.customers.turn.since', { duration: t('vendor.today.duration', { count: days }, days) }) }}</span>
    </template>
    <span v-else class="text-muted">{{ text ?? t(`vendor.customers.turn.stage.${turn.stage}`) }}</span>
  </div>
</template>

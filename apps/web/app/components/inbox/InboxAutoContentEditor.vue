<script setup lang="ts">
import InboxCommerceContentEditor from '@/components/inbox/InboxCommerceContentEditor.vue'
import InboxInteractiveBuilder from '@/components/inbox/InboxInteractiveBuilder.vue'
import type { InboxChannelKind } from '@liwan/contracts'
import { TWILIO_TEXT_MAX, type AutoContentDraft, type AutoContentMode, type TwilioAutoContentOptions } from '@/composables/inbox/inboxAutomation'
import { useInboxCatalogEnabled } from '@/composables/inbox/useInboxCatalog'

// What an automatic message or a rule reply says: plain text, or an interactive message built with the same builder
// the composer uses (reply buttons, a list or a link). The button and row ids the builder generates are the option
// ids a rule can match when the customer answers. With the catalog feature it can also send products from the channel's
// catalog; `channelId` (null for a rule on all channels) says which catalog the products come from. `allowed` narrows
// the modes to what a channel carries and `textMax` its text limit: TikTok's welcome is a text of up to 250 characters.
const draft = defineModel<AutoContentDraft>({ required: true })
const props = withDefaults(defineProps<{ label: string; channelId?: number | null; kind?: InboxChannelKind; allowed?: readonly AutoContentMode[]; textMax?: number; twilio?: TwilioAutoContentOptions }>(), {
  kind: 'whatsapp', allowed: () => ['text', 'interactive', 'commerce'], textMax: 4096,
})
const { t } = useI18n()
const hydrated = useHydrated()
const maxText = computed(() => props.twilio ? TWILIO_TEXT_MAX : props.textMax)
const textLength = computed(() => props.twilio ? Array.from(draft.value.body.trim()).length : draft.value.body.length)
const textError = computed(() => props.twilio && textLength.value > maxText.value
  ? t('inbox.automation.content.twilioBodyLimit', { max: maxText.value })
  : undefined)
const catalogOn = useInboxCatalogEnabled()
// A stored commerce message stays editable even if the feature was switched off since.
const modes = computed<AutoContentMode[]>(() => props.allowed.filter(mode => mode !== 'commerce' || (props.kind !== 'tiktok' && ((catalogOn.value && (!props.twilio || props.twilio.hasMeta)) || draft.value.mode === 'commerce'))))
const modeItems = computed(() => modes.value.map(value => ({ value, label: t(`inbox.automation.content.${value}`) })))
// A mode the channel does not carry (a stored interactive welcome on a TikTok channel) falls back to the first one.
watch(modes, (allowed) => { if (!allowed.includes(draft.value.mode)) draft.value.mode = allowed[0] ?? 'text' }, { immediate: true })
</script>

<template>
  <div class="flex flex-col gap-2" data-testid="inbox-auto-content">
    <SharedSegmentedControl v-model="draft.mode" class="self-start" :items="modeItems" :label="props.label" />
    <UFormField v-if="draft.mode === 'text'" :label="t('inbox.automation.content.body')" :hint="`${textLength}/${maxText}`" :error="textError" required>
      <UTextarea v-model="draft.body" class="w-full" :rows="3" autoresize :maxrows="8" :maxlength="props.twilio ? undefined : maxText" :disabled="!hydrated" data-testid="inbox-auto-content-body" />
    </UFormField>
    <InboxInteractiveBuilder v-else-if="draft.mode === 'interactive'" v-model="draft.interactive" :channel-id="props.channelId" :kind="props.kind" :twilio="!!props.twilio" :forms-available="!props.twilio || props.twilio.hasMeta" />
    <p v-else-if="props.twilio && !props.twilio.hasMeta" class="text-sm text-error" role="alert">{{ t('inbox.settings.channels.twilio.metaRequired') }}</p>
    <InboxCommerceContentEditor v-else v-model="draft.commerce" :twilio="!!props.twilio" :source="props.channelId ? { channelId: props.channelId } : null" />
  </div>
</template>

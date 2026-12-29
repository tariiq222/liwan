<script setup lang="ts">
import { useMediaQuery } from '@vueuse/core'
import type { InboxAttachment, InboxConversationDetail, InboxReplyCreate, InboxTemplate } from '@liwan/contracts'
import InboxTemplatePicker from '@/components/inbox/InboxTemplatePicker.vue'
import { ApiError } from '@/composables/useApi'
import { useInboxCannedReplies, useInboxTyping, useSendInboxNote, useSendInboxReply, useUploadInboxFile } from '@/composables/inbox/useInbox'
import { CHANNEL_KIND_FEATURE, channelKindLabelKey } from '@/composables/inbox/inboxChannelKind'
import { useInboxChannelKindWritable } from '@/composables/inbox/inboxFeatures'
import { TWILIO_TEXT_MAX } from '@/composables/inbox/inboxAutomation'
import { INBOX_CAPTION_MAX, inboxAcceptsCaption, inboxFileSize, inboxUploadAccept, inboxUploadProblem } from '@/composables/inbox/inboxAttachments'
import { channelCarriesTemplates, inboxComposerActions } from '@/composables/inbox/inboxComposerKind'
import { inboxTikTokErrorKey } from '@/composables/inbox/inboxTikTok'
import { emptyInboxDraft, inboxDrafts } from '@/composables/inbox/inboxDrafts'
import { buildCommerceContent, emptyCommerceDraft } from '@/composables/inbox/inboxCommerce'
import { buildInteractive, emptyInteractiveDraft } from '@/composables/inbox/inboxInteractive'
import { buildLocation, emptyLocationDraft } from '@/composables/inbox/inboxLocation'
import { TEMPLATE_CATEGORY_TONE, templatePreview } from '@/composables/inbox/inboxTemplate'
import { HEADER_MEDIA_ACCEPT, buildTemplateReply, dynamicButtons, headerInput, templateReplyReady } from '@/composables/inbox/inboxTemplateSend'
import { durationUnits, formatDuration } from '@/composables/inbox/inboxReportCharts'
import { cannedSuggestions, replyWindowOpen, replyWindowRemaining, windowClosedDescriptionKey, windowClosedErrorKey } from '@/composables/inbox/inboxWindow'

// Three ways to write: a reply (inside the customer-service window) that is text, a file with a caption, a location or
// an interactive message and may quote one message, an approved template with its parameters (WhatsApp's only reply
// after the window), and an internal note the customer never sees. Typing "/" at the start of a reply suggests canned
// replies; typing tells the customer's phone the agent is writing.
// The kind decides what a reply may carry (D3): TikTok takes a text, one image of up to 3 MB without a caption and a
// button card, and has no template, location, product, list or link, so those controls are not offered there.
// `commerceReady`: the conversation's channel has a catalog, so products can be sent from it.
// A kind whose module is off sends nothing: a notice stands in for the reply and only the internal note is written.
const props = defineProps<{ conversation: InboxConversationDetail; replyTo?: { id: number; preview: string } | null; commerceReady?: boolean }>()
const emit = defineEmits<{ 'update:replyTo': [target: { id: number; preview: string } | null] }>()
const { t, locale } = useI18n()
const hydrated = useHydrated()
const toast = useToast()
const { me } = useMe()
const { can } = useAccess()
// A templates manager gets the way to create one; anyone else is told to ask for it. Only creating is offered: that page
// needs the templates capability, which channel administration alone does not give.
const canCreateTemplate = computed(() => can('inbox.templates.manage'))
const newTemplatePath = computed(() => `/inbox/templates/channels/${props.conversation.channel.id}/new`)
const kind = computed(() => props.conversation.channel.kind)
const twilio = computed(() => props.conversation.channel.provider === 'twilio')
const tiktok = computed(() => kind.value === 'tiktok')
// TikTok takes images only, and limits them to some country pairs: where it refuses, the attachment control is off.
const imageBlocked = computed(() => tiktok.value && !props.conversation.image_send_capable)
const actions = computed(() => inboxComposerActions(kind.value, { commerceReady: !!props.commerceReady, twilio: twilio.value, hasMeta: props.conversation.channel.has_meta }))
const kindWritable = useInboxChannelKindWritable(() => kind.value)
// The server's refusal of a send, for a module switched off while the conversation was open.
const refused = ref(false)
const channelOff = computed(() => !kindWritable.value || refused.value)
const chosenMode = ref<'reply' | 'note'>('reply')
const mode = computed({
  get: () => (channelOff.value ? 'note' : chosenMode.value),
  set: (value: 'reply' | 'note') => { chosenMode.value = value },
})
// Reply and note keep their own text, so switching the mode never loses what was typed.
const texts = reactive({ reply: '', note: '' })
const draft = computed({ get: () => texts[mode.value], set: (value: string) => { texts[mode.value] = value } })
const templateId = ref<number | null>(null)
// The picker reads the chosen template by id and hands it back; the reply is built from it.
const selectedTemplate = ref<InboxTemplate | null>(null)
const isSendableTemplate = (template: InboxTemplate) => template.supported
const params = ref<string[]>([])
// The other inputs a template may ask for: its header value (text, a file of this conversation, or a location) and one
// value per button that takes one (a url suffix or a coupon code).
const headerParam = ref('')
const buttonValues = ref<string[]>([])
const headerLocation = ref(emptyLocationDraft())
const headerUpload = ref<{ name: string; attachment: InboxAttachment | null } | null>(null)
const headerError = ref('')
let headerSeq = 0
const highlighted = ref(0)
const suggestionsDismissed = ref(false)
const panel = ref<'location' | 'interactive' | 'products' | null>(null)
const panelMeta = computed(() => {
  if (panel.value === 'location') return { icon: 'i-lucide-map-pin', title: t('inbox.composer.location.title') }
  if (panel.value === 'interactive') return { icon: 'i-lucide-list-checks', title: t('inbox.composer.interactive.title') }
  if (panel.value === 'products') return { icon: 'i-lucide-shopping-bag', title: t('inbox.catalog.picker.title') }
  return null
})
const location = ref(emptyLocationDraft())
const interactive = ref(emptyInteractiveDraft())
const commerce = ref(emptyCommerceDraft())
// The file being attached: sent after the upload finishes, with the draft text as its caption.
const upload = ref<{ name: string; size: number; attachment: InboxAttachment | null } | null>(null)
const uploadError = ref('')
const fileField = ref<{ reset: () => void } | null>(null)
let uploadSeq = 0

// The window closes by itself: a clock that ticks only at the expiry keeps the cached computed honest.
const now = ref(Date.now())
let expiry: ReturnType<typeof setTimeout> | undefined
function scheduleExpiry(endsAt: string | null) {
  clearTimeout(expiry)
  now.value = Date.now()
  if (!endsAt) return
  const remaining = Date.parse(endsAt) - now.value
  if (remaining > 0) expiry = setTimeout(() => { now.value = Date.now() }, remaining + 50)
}
watch(() => props.conversation.reply_window_ends_at, scheduleExpiry, { immediate: true })
// The countdown line is minute-precise, so a one-minute tick refreshes it.
const COUNTDOWN_TICK_MS = 60_000
let ticker: ReturnType<typeof setInterval> | undefined
onMounted(() => { ticker = setInterval(() => { now.value = Date.now() }, COUNTDOWN_TICK_MS) })
onBeforeUnmount(() => { clearTimeout(expiry); clearInterval(ticker) })
const windowOpen = computed(() => replyWindowOpen(props.conversation, now.value))
const remaining = computed(() => mode.value === 'reply' ? replyWindowRemaining(props.conversation, now.value) : null)
const remainingShort = computed(() => remaining.value ? formatDuration(remaining.value.seconds, durationUnits(t), locale.value) : '')
const remainingText = computed(() => remainingShort.value ? t('inbox.composer.windowRemaining', { time: remainingShort.value }) : '')
function toggleMode() { mode.value = mode.value === 'note' ? 'reply' : 'note' }
// A closed window means a template on WhatsApp and nothing at all on TikTok, which carries none (D4).
const templateMode = computed(() => mode.value === 'reply' && !windowOpen.value && channelCarriesTemplates(kind.value))
const blockedWindow = computed(() => mode.value === 'reply' && !windowOpen.value && tiktok.value)
const closedWindow = computed(() => mode.value === 'reply' && !windowOpen.value)
const closedWindowDescription = computed(() => props.conversation.reply_window_ends_at ? t(windowClosedDescriptionKey(kind.value)) : t(`inbox.composer.noWindowByKind.${kind.value}`))
const conversationId = computed(() => props.conversation.id)
const { mutateAsync: sendReply, isPending: replying } = useSendInboxReply(conversationId)
const { mutateAsync: sendNote, isPending: noting } = useSendInboxNote(conversationId)
const sending = computed(() => replying.value || noting.value)
// Below 768px the send button is an icon (its label stays as aria-label and tooltip) so the tools and send share one row.
const isDesktop = useMediaQuery('(min-width: 768px)', { ssrWidth: 1024 })
const sendLabel = computed(() => mode.value === 'note' ? t('inbox.composer.saveNote') : t('inbox.composer.send'))
const { mutateAsync: uploadFile } = useUploadInboxFile(conversationId)
const notifyTyping = useInboxTyping(conversationId)
const { data: canned } = useInboxCannedReplies()
const cannedOpen = ref(false)
const textarea = ref<{ textareaRef?: HTMLTextAreaElement | null } | null>(null)
// Closing the list, by a pick or Escape, hands focus back to the textarea rather than to the button that opened it.
const cannedContent = {
  onCloseAutoFocus: (event: Event) => { event.preventDefault(); textarea.value?.textareaRef?.focus() },
}

const suggestions = computed(() => mode.value === 'reply' && windowOpen.value && !suggestionsDismissed.value ? cannedSuggestions(draft.value, canned.value?.items ?? []) : [])
const headerNeeds = computed(() => selectedTemplate.value ? headerInput(selectedTemplate.value) : null)
const buttonInputs = computed(() => selectedTemplate.value ? dynamicButtons(selectedTemplate.value) : [])
const headerUploading = computed(() => !!headerUpload.value && !headerUpload.value.attachment)
const sendInput = computed(() => ({
  params: params.value,
  headerParam: headerParam.value,
  headerAttachmentId: headerUpload.value?.attachment?.id ?? null,
  headerLocation: buildLocation(headerLocation.value),
  buttonValues: buttonValues.value,
}))
const templateReady = computed(() => !!selectedTemplate.value && isSendableTemplate(selectedTemplate.value) && !headerUploading.value && templateReplyReady(selectedTemplate.value, sendInput.value))
const previewParts = computed(() => selectedTemplate.value
  ? templatePreview(selectedTemplate.value, { params: params.value, headerParam: headerParam.value, headerMediaName: headerUpload.value?.name ?? null }, t('inbox.templates.auth.copyCode'))
  : null)
const textareaLabel = computed(() => mode.value === 'note' ? t('inbox.composer.notePlaceholder') : upload.value ? t('inbox.composer.captionPlaceholder') : t('inbox.composer.placeholder'))
const uploading = computed(() => !!upload.value && !upload.value.attachment)
const captionAllowed = computed(() => !upload.value?.attachment || inboxAcceptsCaption(upload.value.attachment.mimetype, kind.value, twilio.value))
const replyText = computed(() => draft.value.trim())
const textTooLong = computed(() => (
  twilio.value && mode.value === 'reply' && !upload.value && !panel.value && Array.from(replyText.value).length > TWILIO_TEXT_MAX
))
const captionTooLong = computed(() => mode.value === 'reply' && !!upload.value && captionAllowed.value && replyText.value.length > INBOX_CAPTION_MAX)
const quoted = computed(() => (!twilio.value && mode.value === 'reply' && !templateMode.value ? props.replyTo ?? null : null))
const composing = computed(() => mode.value === 'reply' && !templateMode.value)
const replyReady = computed(() => {
  if (panel.value === 'location') return !!buildLocation(location.value)
  if (panel.value === 'interactive') return !!buildInteractive(interactive.value, kind.value, twilio.value)
  if (panel.value === 'products') return !!buildCommerceContent(commerce.value, twilio.value)
  return !uploading.value && !captionTooLong.value && !textTooLong.value && (!!upload.value || !!replyText.value)
})
const canSend = computed(() => hydrated.value && !sending.value && (templateMode.value ? templateReady.value : mode.value === 'note' ? !!draft.value.trim() : replyReady.value))

watch(draft, () => { suggestionsDismissed.value = false; highlighted.value = 0 })
// A restored draft keeps its parameters; choosing another template starts them empty.
watch(selectedTemplate, (template, previous) => {
  if (previous && previous.id !== template?.id) resetTemplateInputs()
  const count = template?.param_count ?? 0
  if (params.value.length !== count) params.value = Array.from({ length: count }, (_, index) => params.value[index] ?? '')
  const buttons = template ? dynamicButtons(template).length : 0
  if (buttonValues.value.length !== buttons) buttonValues.value = Array.from({ length: buttons }, (_, index) => buttonValues.value[index] ?? '')
})

function resetTemplateInputs() {
  params.value = []
  headerParam.value = ''
  buttonValues.value = []
  headerLocation.value = emptyLocationDraft()
  discardHeaderUpload()
}
function discardHeaderUpload() {
  headerSeq++
  headerUpload.value = null
  headerError.value = ''
}
const FAMILY = { image: (type: string) => type.startsWith('image/'), video: (type: string) => type.startsWith('video/'), document: (type: string) => !/^(image|video|audio)\//.test(type) }

// Drafts live per conversation (the workspace keys this component by conversation). Restored after mount so the
// server-rendered and first client render agree; every change is stored, and a successful send clears what it sent.
const hydratedDraft = ref(false)
onMounted(() => {
  if (me.value?.id) {
    const stored = inboxDrafts.get(me.value.id, props.conversation.id)
    texts.reply = stored.reply
    texts.note = stored.note
    templateId.value = stored.templateId
    params.value = stored.params
    headerParam.value = stored.headerParam
    buttonValues.value = stored.buttonParams
    if (!twilio.value && stored.replyTo && !props.replyTo) emit('update:replyTo', stored.replyTo)
    if (stored.location) { location.value = stored.location; panel.value = 'location' }
    if (stored.interactive) { interactive.value = stored.interactive; panel.value = 'interactive' }
  }
  hydratedDraft.value = true
})
watch([() => texts.reply, () => texts.note, templateId, params, headerParam, buttonValues, () => props.replyTo, panel, location, interactive], () => {
  if (!hydratedDraft.value || !me.value?.id) return
  inboxDrafts.set(me.value.id, props.conversation.id, {
    ...emptyInboxDraft(),
    reply: texts.reply,
    note: texts.note,
    templateId: templateId.value,
    params: [...params.value],
    headerParam: headerParam.value,
    buttonParams: [...buttonValues.value],
    replyTo: twilio.value ? null : props.replyTo ?? null,
    location: panel.value === 'location' ? { ...location.value } : null,
    interactive: panel.value === 'interactive' ? JSON.parse(JSON.stringify(interactive.value)) : null,
  })
}, { deep: true })

// Opening a panel starts it empty and closing it discards it, so no half-built message lingers in the draft.
function togglePanel(next: 'location' | 'interactive' | 'products') {
  const closing = panel.value === next
  panel.value = closing ? null : next
  if (next === 'location') location.value = emptyLocationDraft()
  else if (next === 'products') commerce.value = emptyCommerceDraft(t('inbox.catalog.picker.defaultSection'))
  else interactive.value = emptyInteractiveDraft()
  if (!closing) discardUpload()
}
function discardUpload() {
  uploadSeq++
  upload.value = null
  uploadError.value = ''
}

async function onFilePicked(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  fileField.value?.reset()
  if (!file) return
  discardUpload()
  const problem = inboxUploadProblem(file, kind.value, twilio.value)
  if (problem) {
    uploadError.value = t(`inbox.composer.upload.${problem.reason}`, { name: file.name, limit: problem.reason === 'tooLarge' ? problem.limitMb : 0 })
    return
  }
  panel.value = null
  const current = ++uploadSeq
  upload.value = { name: file.name, size: file.size, attachment: null }
  try {
    const attachment = await uploadFile(file)
    if (current === uploadSeq && upload.value) upload.value.attachment = attachment
  } catch (e) {
    if (current !== uploadSeq) return
    upload.value = null
    uploadError.value = e instanceof ApiError && e.status === 413 ? t('inbox.composer.upload.tooLargeServer') : t('inbox.composer.upload.failed')
  }
}

async function onHeaderPicked(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  input.value = ''
  if (!file || headerNeeds.value?.kind !== 'media') return
  discardHeaderUpload()
  const problem = inboxUploadProblem(file, kind.value)
  if (problem) {
    headerError.value = t(`inbox.composer.upload.${problem.reason}`, { name: file.name, limit: problem.reason === 'tooLarge' ? problem.limitMb : 0 })
    return
  }
  if (!FAMILY[headerNeeds.value.media](file.type)) {
    headerError.value = t(`inbox.composer.headerWrongType.${headerNeeds.value.media}`, { name: file.name })
    return
  }
  const current = ++headerSeq
  headerUpload.value = { name: file.name, attachment: null }
  try {
    const attachment = await uploadFile(file)
    if (current === headerSeq && headerUpload.value) headerUpload.value.attachment = attachment
  } catch (e) {
    if (current !== headerSeq) return
    headerUpload.value = null
    headerError.value = e instanceof ApiError && e.status === 413 ? t('inbox.composer.upload.tooLargeServer') : t('inbox.composer.upload.failed')
  }
}

// Inserting text at the caret rather than replacing the draft: picking a canned reply used to wipe whatever the agent
// had already typed, which lost their words with no undo.
function insertAtCaret(body: string) {
  const element = textarea.value?.textareaRef
  const current = draft.value
  // The suggestion list shows only while the whole draft is a shortcut («/شكر»), and picking one must consume it: inserting
  // at the caret left `/شكر` in the message, which then went to the customer with the reply.
  if (/^\/\S*$/.test(current.trim())) {
    draft.value = body
    void nextTick(() => {
      const target = element
      if (!target) return
      target.focus()
      target.setSelectionRange(body.length, body.length)
    })
    return
  }
  if (!element) {
    draft.value = current ? `${current}${current.endsWith(' ') ? '' : ' '}${body}` : body
    return
  }
  const start = element.selectionStart ?? current.length
  const end = element.selectionEnd ?? start
  draft.value = `${current.slice(0, start)}${body}${current.slice(end)}`
  void nextTick(() => {
    const caret = start + body.length
    element.focus()
    element.setSelectionRange(caret, caret)
  })
}

function pickSuggestion(body: string) {
  insertAtCaret(body)
}
// A canned reply is text: it returns from a structured panel to text composition so the textarea shows it and send sends it.
function pickCanned(body: string) {
  panel.value = null
  pickSuggestion(body)
  cannedOpen.value = false
}
// The indicator follows real keystrokes only: restoring a draft or picking a canned reply is not typing.
const isTypingKey = (event: KeyboardEvent) => !event.ctrlKey && !event.metaKey && (event.key.length === 1 || event.key === 'Backspace' || event.key === 'Process')
function onKeydown(event: KeyboardEvent) {
  if (composing.value && isTypingKey(event)) notifyTyping()
  if (suggestions.value.length) {
    if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
      event.preventDefault()
      const step = event.key === 'ArrowDown' ? 1 : -1
      highlighted.value = (highlighted.value + step + suggestions.value.length) % suggestions.value.length
      return
    }
    if (event.key === 'Tab' || (event.key === 'Enter' && !event.shiftKey)) {
      event.preventDefault()
      pickSuggestion(suggestions.value[highlighted.value]!.body)
      return
    }
    if (event.key === 'Escape') {
      event.preventDefault()
      suggestionsDismissed.value = true
      return
    }
  }
  if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) {
    event.preventDefault()
    void submit()
  }
}

// What the reply carries: the open panel, else the uploaded file with the text as its caption, else the text.
type FreeFormReply = Exclude<InboxReplyCreate, { template_id: number }>

/** The reply payload and whether it carries the typed text (a location, an interactive message or an audio file does not). */
function replyContent(): { content: FreeFormReply, usesText: boolean } {
  if (panel.value === 'location') return { content: { location: buildLocation(location.value)! }, usesText: false }
  if (panel.value === 'interactive') return { content: { interactive: buildInteractive(interactive.value, kind.value, twilio.value)! }, usesText: false }
  if (panel.value === 'products') return { content: { commerce: buildCommerceContent(commerce.value, twilio.value)! }, usesText: false }
  const caption = replyText.value
  const attachment = upload.value?.attachment
  if (!attachment) return { content: { body: caption }, usesText: true }
  const withCaption = !!caption && captionAllowed.value
  return { content: { attachment_id: attachment.id, ...(withCaption ? { caption } : {}) }, usesText: withCaption }
}

async function submit() {
  if (!canSend.value) return
  try {
    if (templateMode.value) {
      await sendReply(buildTemplateReply(selectedTemplate.value!, sendInput.value))
      templateId.value = null
      resetTemplateInputs()
    } else if (mode.value === 'note') {
      await sendNote({ body: draft.value.trim() })
      texts.note = ''
    } else {
      const { content, usesText } = replyContent()
      await sendReply({ ...content, ...(quoted.value ? { reply_to_id: quoted.value.id } : {}) })
      // Text that was not part of the sent message stays as the draft.
      if (usesText) texts.reply = ''
      panel.value = null
      discardUpload()
      emit('update:replyTo', null)
    }
  } catch (e) {
    if (e instanceof ApiError && e.code === 'feature_not_included' && e.details?.feature === CHANNEL_KIND_FEATURE[kind.value]) {
      refused.value = true
      return
    }
    // The draft stays so nothing typed is lost; the server's reason (for example a closed window) is shown translated,
    // and the closed window says the line of this conversation's kind, not one shared sentence for both kinds.
    const key = windowClosedErrorKey(e, kind.value) ?? inboxTikTokErrorKey(e)
    toast.add({ title: key ? t(key) : e instanceof Error ? e.message : t('errors.generic'), color: 'error' })
  }
}
</script>

<template>
  <form class="flex flex-col gap-2.5 border-t border-default bg-default px-4 py-3 md:px-5" data-testid="inbox-composer" @submit.prevent="submit">
    <UAlert v-if="channelOff" color="neutral" variant="subtle" icon="i-lucide-circle-pause" data-testid="inbox-channel-off" :title="t('inbox.composer.channelOff.title', { kind: t(channelKindLabelKey(kind)) })" :description="t('inbox.composer.channelOff.description')" />
    <div v-if="closedWindow" class="flex flex-col overflow-hidden rounded-card border-[1.5px] border-default bg-default">
      <div
        class="liwan-touch-target-row-actions flex items-center justify-between gap-2 bg-status-info-soft/55 px-3.5 py-2"
        :class="{ 'border-b border-default/60': templateMode }"
        data-testid="inbox-window-closed"
      >
        <div class="flex min-w-0 items-center gap-2 text-xs">
          <UIcon name="i-lucide-clock" class="size-3.5 shrink-0 text-status-info-foreground" aria-hidden="true" />
          <span class="shrink-0 font-semibold text-status-info-foreground">{{ t('inbox.composer.windowClosed') }}</span>
          <span class="min-w-0 truncate text-muted" :title="closedWindowDescription">· {{ closedWindowDescription }}</span>
        </div>
        <UTooltip :text="t('inbox.composer.note')">
          <UButton
            type="button"
            size="sm"
            color="neutral"
            variant="ghost"
            icon="i-lucide-sticky-note"
            class="shrink-0"
            :label="isDesktop ? t('inbox.composer.note') : undefined"
            :aria-label="t('inbox.composer.note')"
            :disabled="!hydrated || sending"
            data-testid="inbox-mode-toggle"
            @click="toggleMode"
          />
        </UTooltip>
      </div>
      <div v-if="templateMode" class="flex flex-col gap-2.5 p-3">
        <InboxTemplatePicker v-model="templateId" v-model:template="selectedTemplate" :channel-id="props.conversation.channel.id" :accept="isSendableTemplate" :disabled="!hydrated || sending" :aria-label="t('inbox.composer.template')" data-testid="inbox-template-select">
          <template #empty>
            <p v-if="canCreateTemplate" class="flex flex-wrap items-center gap-x-3 gap-y-1 text-sm text-muted" data-testid="inbox-no-templates">
              {{ t('inbox.composer.noTemplatesManage') }}
              <UButton :to="newTemplatePath" size="xs" color="neutral" variant="outline" icon="i-lucide-plus" :label="t('inbox.composer.createTemplate')" data-testid="inbox-create-template" />
            </p>
            <p v-else class="text-sm text-muted" data-testid="inbox-no-templates">{{ t('inbox.composer.noTemplates') }}</p>
          </template>
        </InboxTemplatePicker>
        <div v-if="selectedTemplate" class="flex flex-col gap-2">
          <div class="liwan-thin-scroll flex max-h-[min(44svh,22rem)] flex-col gap-2 overflow-y-auto pe-1">
            <p v-if="selectedTemplate.category === 'marketing'" class="flex items-center gap-1.5 text-xs text-muted" data-testid="inbox-template-marketing-note">
              <SharedStatusBadge size="sm" :tone="TEMPLATE_CATEGORY_TONE.marketing" :label="t('inbox.templates.category.marketing')" />{{ t('inbox.composer.marketingNote') }}
            </p>
            <UFormField v-if="headerNeeds?.kind === 'text'" :label="t('inbox.composer.headerParam')" required>
              <UInput v-model="headerParam" class="w-full" maxlength="60" :disabled="!hydrated || sending" data-testid="inbox-template-header-param" />
            </UFormField>
            <UFormField
              v-else-if="headerNeeds?.kind === 'media'"
              :label="t('inbox.composer.headerMedia', { kind: t(`inbox.templates.header.${headerNeeds.media}`) })"
              required
              :error="headerError || undefined"
              data-testid="inbox-template-header-media"
            >
              <div class="flex flex-wrap items-center gap-2">
                <SharedFileField :accept="HEADER_MEDIA_ACCEPT[headerNeeds.media]" :label="t('inbox.composer.attach')" :show-file-name="false" :disabled="!hydrated || sending || headerUploading" data-testid="inbox-template-header-file" @change="onHeaderPicked" />
                <span v-if="headerUpload" class="inline-flex min-w-0 items-center gap-1.5 text-sm"><UIcon name="i-lucide-paperclip" class="size-4 shrink-0 text-muted" aria-hidden="true" /><bdi class="truncate">{{ headerUpload.name }}</bdi><UIcon v-if="headerUploading" name="i-lucide-loader-circle" class="size-3.5 animate-spin text-muted" aria-hidden="true" /></span>
                <UButton v-if="headerUpload" type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-x" :aria-label="t('inbox.composer.removeFile')" @click="discardHeaderUpload" />
              </div>
            </UFormField>
            <InboxLocationForm v-else-if="headerNeeds?.kind === 'location'" v-model="headerLocation" />
            <UFormField v-for="(_, index) in params" :key="index" :label="selectedTemplate.category === 'authentication' ? t('inbox.composer.code') : t('inbox.composer.param', { n: index + 1 })" required>
              <UInput v-model="params[index]" class="w-full" maxlength="1024" :disabled="!hydrated || sending" />
            </UFormField>
            <UFormField v-for="(button, position) in buttonInputs" :key="button.index" :label="button.type === 'copy_code' ? t('inbox.composer.couponCode') : t('inbox.composer.urlSuffix', { text: button.text })" required>
              <UInput v-model="buttonValues[position]" class="w-full" dir="ltr" maxlength="2000" :disabled="!hydrated || sending" :data-testid="`inbox-template-button-param-${position}`" />
            </UFormField>
            <SharedSubCard tone="tinted">
              <p class="mb-2 text-xs text-muted">{{ t('inbox.composer.preview') }}</p>
              <InboxTemplatePreview v-if="previewParts" :parts="previewParts" />
            </SharedSubCard>
          </div>
          <div class="flex items-center justify-end border-t border-default/60 pt-2">
            <UTooltip :text="sendLabel" :disabled="isDesktop" class="shrink-0">
              <UButton type="submit" size="sm" icon="i-lucide-send" :disabled="!canSend" :loading="sending" :label="isDesktop ? sendLabel : undefined" :aria-label="sendLabel" data-testid="inbox-send" />
            </UTooltip>
          </div>
        </div>
      </div>
    </div>
    <div
      v-else
      class="flex flex-col rounded-card border-[1.5px] transition-colors"
      :class="mode === 'note'
        ? 'border-(--status-warning-border) bg-status-warning-soft/45 focus-within:border-status-warning focus-within:ring-2 focus-within:ring-[color-mix(in_srgb,var(--status-warning)_20%,transparent)]'
        : 'border-default bg-default focus-within:border-(--app-accent,var(--primary)) focus-within:ring-2 focus-within:ring-[color-mix(in_srgb,var(--app-accent,var(--primary))_14%,transparent)]'"
    >
      <div
        v-if="!channelOff && (quoted || uploadError || upload || captionTooLong || textTooLong || !captionAllowed || suggestions.length)"
        class="flex flex-col gap-2 px-3 pt-2.5"
        :class="{ 'pb-2.5': !(mode === 'note' || (!panel && captionAllowed)) }"
      >
        <div v-if="quoted" class="flex items-center gap-2 rounded-control border-s-2 border-(--app-accent,var(--primary)) bg-elevated/60 py-1.5 ps-3 pe-1 text-sm" data-testid="inbox-reply-chip">
          <UIcon name="i-lucide-reply" class="size-4 shrink-0 text-muted" aria-hidden="true" />
          <p class="min-w-0 flex-1 truncate"><span class="font-medium">{{ t('inbox.composer.replyingTo') }}</span> <span class="text-muted">{{ quoted.preview || t('inbox.composer.quotedMedia') }}</span></p>
          <UButton type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-x" :aria-label="t('inbox.composer.cancelReplyTo')" @click="emit('update:replyTo', null)" />
        </div>
        <p v-if="uploadError" class="text-sm text-error" role="alert" data-testid="inbox-upload-error">{{ uploadError }}</p>
        <div v-if="upload" class="flex items-center gap-2 rounded-control bg-elevated/60 px-3 py-1.5 text-sm" data-testid="inbox-upload">
          <UIcon name="i-lucide-paperclip" class="size-4 shrink-0 text-muted" aria-hidden="true" />
          <span class="min-w-0 flex-1 truncate">{{ upload.name }}</span>
          <span class="shrink-0 text-xs text-muted">{{ inboxFileSize(upload.size, t) }}</span>
          <span v-if="uploading" class="inline-flex shrink-0 items-center gap-1 text-xs text-muted" role="status"><UIcon name="i-lucide-loader-circle" class="size-3.5 animate-spin" aria-hidden="true" />{{ t('inbox.composer.uploading') }}</span>
          <UButton type="button" color="neutral" variant="ghost" size="sm" icon="i-lucide-x" :aria-label="t('inbox.composer.removeFile')" @click="discardUpload" />
        </div>
        <p v-if="captionTooLong" class="text-xs text-error" role="alert" data-testid="inbox-caption-too-long">{{ t('inbox.composer.captionTooLong', { max: INBOX_CAPTION_MAX }) }}</p>
        <p v-else-if="textTooLong" class="text-xs text-error" role="alert" data-testid="inbox-text-too-long">{{ t('inbox.composer.textTooLong', { max: TWILIO_TEXT_MAX }) }}</p>
        <p v-else-if="!captionAllowed" class="text-xs text-muted" data-testid="inbox-no-caption">{{ t('inbox.composer.noCaption') }}</p>
        <ul v-if="suggestions.length" id="inbox-canned-list" role="listbox" :aria-label="t('inbox.composer.canned')" class="overflow-hidden rounded-control bg-default text-sm ring ring-default">
          <li
            v-for="(reply, index) in suggestions"
            :id="`inbox-canned-${index}`"
            :key="reply.id"
            role="option"
            :aria-selected="index === highlighted"
            class="flex cursor-pointer gap-2 px-3 py-1.5 text-start hover:bg-elevated"
            :class="{ 'bg-elevated': index === highlighted }"
            @mousedown.prevent="pickSuggestion(reply.body)"
          >
            <span class="shrink-0 font-medium">/{{ reply.shortcut.replace(/^\//, '') }}</span>
            <span class="min-w-0 truncate text-muted">{{ reply.body }}</span>
          </li>
        </ul>
      </div>
      <div
        v-if="mode === 'reply' && panelMeta"
        class="overflow-hidden"
        :class="quoted || uploadError || upload || captionTooLong || textTooLong || !captionAllowed || suggestions.length ? 'border-t border-default/60' : 'rounded-t-[calc(var(--radius-card)-1.5px)]'"
      >
        <div class="flex items-center justify-between gap-2 border-b border-default/60 bg-elevated/40 px-3 py-2">
          <span class="flex min-w-0 items-center gap-1.5 text-sm font-semibold text-highlighted">
            <UIcon :name="panelMeta.icon" class="size-4 shrink-0 text-(--app-accent-text,var(--ui-primary))" aria-hidden="true" />
            <span class="truncate">{{ panelMeta.title }}</span>
          </span>
          <UButton type="button" color="neutral" variant="ghost" size="xs" square icon="i-lucide-x" :aria-label="t('nav.panel.close')" data-testid="inbox-panel-close" @click="panel = null" />
        </div>
        <div class="liwan-thin-scroll max-h-[min(44svh,22rem)] overflow-y-auto px-3 py-2.5" data-testid="inbox-panel-body">
          <InboxLocationForm v-if="panel === 'location'" v-model="location" />
          <InboxInteractiveBuilder v-else-if="panel === 'interactive'" v-model="interactive" :channel-id="props.conversation.channel.id" :kind="kind" :twilio="twilio" :forms-available="!twilio || props.conversation.channel.has_meta === true" />
          <InboxCommerceContentEditor v-else-if="panel === 'products'" v-model="commerce" :twilio="twilio" :source="{ conversationId: props.conversation.id }" />
        </div>
      </div>
      <UTextarea
        v-if="mode === 'note' || (!panel && captionAllowed)"
        ref="textarea"
        v-model="draft"
        variant="none"
        :rows="2"
        autoresize
        class="w-full"
        :ui="{ base: 'bg-transparent px-3.5 pt-3 pb-2 ring-0 focus-visible:ring-0 shadow-none placeholder:text-muted/80' }"
        :maxrows="8"
        :maxlength="mode === 'reply' && upload ? INBOX_CAPTION_MAX : 4096"
        role="combobox"
        aria-autocomplete="list"
        aria-controls="inbox-canned-list"
        :aria-expanded="suggestions.length > 0"
        :aria-activedescendant="suggestions.length ? `inbox-canned-${highlighted}` : undefined"
        :aria-label="textareaLabel"
        :placeholder="textareaLabel"
        :disabled="!hydrated || sending"
        @keydown="onKeydown"
      />
      <div class="liwan-touch-target-row-actions flex flex-wrap items-center gap-1.5 border-t border-default/60 px-2.5 py-2">
        <UTooltip v-if="!channelOff" :text="mode === 'note' ? t('inbox.composer.reply') : t('inbox.composer.note')">
          <UButton
            type="button"
            size="sm"
            :square="mode === 'reply' || !isDesktop"
            :color="mode === 'note' ? 'warning' : 'neutral'"
            :variant="mode === 'note' ? 'soft' : 'ghost'"
            icon="i-lucide-sticky-note"
            :label="mode === 'note' && isDesktop ? t('inbox.composer.note') : undefined"
            :aria-label="t('inbox.composer.note')"
            :aria-pressed="mode === 'note'"
            :disabled="!hydrated || sending"
            data-testid="inbox-mode-toggle"
            @click="toggleMode"
          />
        </UTooltip>
        <span v-if="mode === 'reply'" aria-hidden="true" class="mx-0.5 h-4 w-px bg-(--ui-border)" />
        <div v-if="mode === 'reply'" class="flex min-w-0 flex-wrap items-center gap-1" role="toolbar" :aria-label="t('inbox.composer.attachments')">
          <UTooltip v-if="actions.includes('attach')" :text="imageBlocked ? t('inbox.composer.imageUnavailable') : t('inbox.composer.attach')">
            <span class="inline-flex [&_button]:min-h-(--liwan-control-h-sm) [&_button]:min-w-(--liwan-control-h-sm) [&_button]:border-0 [&_button]:bg-transparent [&_button]:shadow-none [&_button]:ring-0 [&_button]:hover:bg-elevated"><SharedFileField ref="fileField" icon-only :accept="inboxUploadAccept(kind, twilio)" :label="t('inbox.composer.attach')" :show-file-name="false" :disabled="!hydrated || sending || uploading || imageBlocked" data-testid="inbox-attach" @change="onFilePicked" /></span>
          </UTooltip>
          <UTooltip v-if="actions.includes('location')" :text="t('inbox.composer.location.title')">
            <UButton type="button" size="sm" square :color="panel === 'location' ? 'primary' : 'neutral'" :variant="panel === 'location' ? 'soft' : 'ghost'" icon="i-lucide-map-pin" :aria-label="t('inbox.composer.location.title')" :aria-pressed="panel === 'location'" :disabled="!hydrated || sending" data-testid="inbox-location-toggle" @click="togglePanel('location')" />
          </UTooltip>
          <UTooltip v-if="actions.includes('interactive')" :text="t('inbox.composer.interactive.title')">
            <UButton type="button" size="sm" square :color="panel === 'interactive' ? 'primary' : 'neutral'" :variant="panel === 'interactive' ? 'soft' : 'ghost'" icon="i-lucide-list-checks" :aria-label="t('inbox.composer.interactive.title')" :aria-pressed="panel === 'interactive'" :disabled="!hydrated || sending" data-testid="inbox-interactive-toggle" @click="togglePanel('interactive')" />
          </UTooltip>
          <UTooltip v-if="actions.includes('products')" :text="t('inbox.catalog.picker.title')">
            <UButton type="button" size="sm" square :color="panel === 'products' ? 'primary' : 'neutral'" :variant="panel === 'products' ? 'soft' : 'ghost'" icon="i-lucide-shopping-bag" :aria-label="t('inbox.catalog.picker.title')" :aria-pressed="panel === 'products'" :disabled="!hydrated || sending" data-testid="inbox-products-toggle" @click="togglePanel('products')" />
          </UTooltip>
          <UPopover v-model:open="cannedOpen" :content="cannedContent">
            <UTooltip :text="t('inbox.composer.cannedHint')">
              <UButton type="button" size="sm" square :color="cannedOpen ? 'primary' : 'neutral'" :variant="cannedOpen ? 'soft' : 'ghost'" icon="i-lucide-message-square-text" :aria-label="t('inbox.composer.cannedButton')" :disabled="!hydrated || sending" data-testid="inbox-canned-button" />
            </UTooltip>
            <template #content>
              <ul v-if="canned?.items.length" class="max-h-64 w-72 max-w-[calc(100vw-2rem)] overflow-y-auto p-1 text-sm" role="list" :aria-label="t('inbox.composer.canned')" data-testid="inbox-canned-menu">
                <li v-for="reply in canned.items" :key="reply.id">
                  <button type="button" class="flex w-full min-h-11 items-baseline gap-2 rounded-control px-2 py-1.5 text-start hover:bg-elevated focus-visible:bg-elevated md:min-h-0" @click="pickCanned(reply.body)">
                    <span class="shrink-0 font-medium">/{{ reply.shortcut.replace(/^\//, '') }}</span>
                    <span class="min-w-0 truncate text-muted">{{ reply.body }}</span>
                  </button>
                </li>
              </ul>
              <p v-else class="w-72 max-w-[calc(100vw-2rem)] p-3 text-sm text-muted" data-testid="inbox-canned-empty">{{ t('inbox.composer.cannedEmpty') }}</p>
            </template>
          </UPopover>
        </div>
        <UTooltip v-if="mode === 'reply' && remaining" :text="remainingText">
          <p class="ms-1 inline-flex items-center gap-1 rounded-inner px-2 py-1 text-xs font-medium tabular-nums" :class="remaining.warning ? 'bg-status-warning-soft text-status-warning-foreground ring-1 ring-(--status-warning-border)' : 'bg-elevated text-muted'" :aria-label="remainingText" data-testid="inbox-window-remaining">
            <UIcon name="i-lucide-clock" class="size-3.5 shrink-0" aria-hidden="true" />
            <span>{{ remainingShort }}</span>
          </p>
        </UTooltip>
        <p v-else-if="mode === 'note'" class="min-w-0 px-1 text-xs text-muted">{{ t('inbox.composer.noteHint') }}</p>
        <UTooltip :text="sendLabel" :disabled="isDesktop" class="ms-auto shrink-0">
          <UButton type="submit" size="sm" icon="i-lucide-send" :disabled="!canSend" :loading="sending" :label="isDesktop ? sendLabel : undefined" :aria-label="sendLabel" data-testid="inbox-send" />
        </UTooltip>
      </div>
    </div>
  </form>
</template>

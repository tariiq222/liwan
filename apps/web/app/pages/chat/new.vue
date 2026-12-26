<script setup lang="ts">
import ConversationList from '@/components/chat/ConversationList.vue'
import { owningListBack } from '@/utils/recordListOrigin'
import { ApiError } from '@/composables/useApi'
import { avatarProps } from '@liwan/ui/app/utils/avatarTone'
import { parseChatListRoute, serializeChatListRoute, type ChatListRoute } from '@/utils/chatState'
import { refDebounced } from '@vueuse/core'
import { useChatWritable } from '@/composables/useChat'

const { t } = useI18n()
const hydrated = useHydrated()
const writable = useChatWritable()
const route = useRoute()
const routeState = computed(() => parseChatListRoute(route.query))
const listQuery = computed(() => serializeChatListRoute(routeState.value))
const router = useRouter()
const sourcePaths = useRecordListPaths(['/chat'])
const backTo = computed(() => {
  const { kind: _kind, ...query } = route.query
  return owningListBack(query, sourcePaths.value, route.hash)
})
const kind = computed(() => route.query.kind === 'group' || route.query.kind === 'channel' ? route.query.kind : 'direct')
const kindItems = computed(() => [
  { value: 'direct', label: t('chat.newDirect'), icon: 'i-lucide-message-circle' },
  { value: 'group', label: t('chat.group'), icon: 'i-lucide-users-round' },
  { value: 'channel', label: t('chat.channel'), icon: 'i-lucide-hash' },
])
function setKind(next: string) {
  if (next === kind.value) return
  void router.push({ path: '/chat/new', query: { ...route.query, kind: next } })
}
const copy = computed(() => ({
  direct: { title: 'chat.newTitle', description: 'chat.newDescription', submit: 'chat.create', error: 'chat.needDirectRecipient' },
  group: { title: 'chat.newGroupTitle', description: 'chat.newGroupDescription', submit: 'chat.createGroup', error: 'chat.needGroupRecipients' },
  channel: { title: 'chat.newChannelTitle', description: 'chat.newChannelDescription', submit: 'chat.createChannel', error: 'chat.needChannelName' },
})[kind.value])
// The list beside the form keeps its filters in the URL query next to the creation kind.
function updateList(next: ChatListRoute) {
  void router.replace({ path: route.path, query: { ...route.query, ...serializeChatListRoute(next) } })
}
const selected = ref<{ id: number; name: string }[]>([])
const recipientQ = ref('')
const debouncedRecipientQ = refDebounced(recipientQ, 250)
const recipientsQuery = useChatRecipients(() => debouncedRecipientQ.value.trim(), 0, computed(() => writable.value && kind.value !== 'channel'))
const recipientsError = computed(() => recipientsQuery.error.value)
const recipientsLoading = computed(() => recipientsQuery.isLoading.value || recipientsQuery.isFetching.value || recipientQ.value.trim() !== debouncedRecipientQ.value.trim())
// Retain selected names when the server search changes; only chat-eligible users are new choices.
const recipientItems = computed(() => {
  const people = new Map(selected.value.map(person => [person.id, person.name]))
  if (!recipientsError.value && !recipientsLoading.value) {
    for (const person of recipientsQuery.data.value?.items ?? []) people.set(person.id, person.name)
  }
  return [...people].map(([value, label]) => ({ value, label }))
})
const groupName = ref('')
const submitError = ref('')
const errorField = ref<'recipient' | 'name' | null>(null)
let submitting = false
const { mutateAsync: create, isPending } = useCreateConversation()
const selectedIds = computed(() => selected.value.map(item => item.id))
function snapshot() {
  return JSON.stringify([selected.value.map(item => item.id), groupName.value])
}
const baseline = ref(snapshot())
const dirty = computed(() => snapshot() !== baseline.value)
watch(kind, () => {
  selected.value = []
  recipientQ.value = ''
  groupName.value = ''
  submitError.value = ''
  errorField.value = null
  baseline.value = snapshot()
})

function setSelected(value: unknown) {
  if (!hydrated.value || !writable.value) return
  const ids = Array.isArray(value) ? value : value == null ? [] : [value]
  selected.value = recipientItems.value.filter(person => ids.includes(person.value)).map(person => ({ id: person.value, name: person.label }))
  if (errorField.value === 'recipient') { submitError.value = ''; errorField.value = null }
}

function removePerson(id: number) {
  selected.value = selected.value.filter(item => item.id !== id)
}

watch(groupName, () => {
  if (errorField.value === 'name') { submitError.value = ''; errorField.value = null }
})

async function submit() {
  if (!hydrated.value || !writable.value || submitting || isPending.value) return
  submitError.value = ''
  errorField.value = null
  const type = kind.value
  const invalid = type === 'channel' ? !groupName.value.trim() : type === 'group' ? selected.value.length < 2 : selected.value.length !== 1
  if (invalid) {
    submitError.value = t(copy.value.error)
    errorField.value = type === 'channel' ? 'name' : 'recipient'
    await nextTick()
    document.getElementById(type === 'channel' ? 'chat-group-name' : 'chat-recipient-search')?.focus()
    return
  }
  submitting = true
  try {
    const conversation = await create(
      type !== 'channel'
        ? {
            type,
            user_ids: selected.value.map(item => item.id),
            ...(type === 'group' ? { name: groupName.value.trim() || undefined } : {}),
          }
        : { type: 'channel', name: groupName.value.trim() },
    )
    baseline.value = snapshot()
    await nextTick()
    await navigateTo({ path: `/chat/${conversation.id}`, query: { ...listQuery.value, returnTo: router.resolve(backTo.value).fullPath } }, { replace: true })
  } catch (error) {
    submitError.value = error instanceof ApiError ? error.message : t('errors.generic')
  } finally { submitting = false }
}
</script>

<template>
  <SharedPageContainer>
    <SharedForbiddenState v-if="!writable" :description="t('chat.readOnlyDescription')" />
    <SharedPageHeader v-if="writable" :title="t(copy.title)" :back-to="backTo" :back-label="t('chat.title')" compact />
    <SharedConversationLayout v-if="writable" :has-selection="true" data-testid="chat-create-layout">
      <template #list>
        <ConversationList class="min-h-0 flex-1" :route-state="routeState" @update:route-state="updateList" />
      </template>
      <template #header>
        <header class="flex shrink-0 flex-wrap items-center justify-between gap-(--liwan-gap-card) border-b-[1.5px] border-default bg-default px-4 py-3">
          <div class="min-w-0 flex-1">
            <p class="text-(length:--liwan-fs-conversation-title)/[1.3] font-semibold text-highlighted">{{ t(copy.title) }}</p>
            <p class="text-sm text-muted">{{ t(copy.description) }}</p>
          </div>
          <div class="liwan-thin-scroll max-w-full overflow-x-auto">
            <SharedSegmentedControl
              data-testid="chat-create-kind"
              size="sm"
              class="min-w-max [&_button]:shrink-0 [&_button]:whitespace-nowrap"
              :model-value="kind"
              :items="kindItems"
              :label="t('chat.kindLabel')"
              @update:model-value="setKind"
            />
          </div>
        </header>
      </template>
      <template #thread>
        <div class="min-h-0 flex-1 overflow-y-auto p-4 sm:p-6">
          <form id="chat-create-form" data-testid="chat-create-form" :aria-label="t(copy.title)" class="mx-auto w-full max-w-xl space-y-(--liwan-gap-section)" @submit.prevent="submit">
            <SharedUnsavedChanges :dirty="dirty" guard-route-updates :ignore-query-keys="['q', 'filter', 'offset']" />
            <UAlert v-if="submitError" role="alert" color="error" variant="subtle" :title="submitError" />
            <SharedFormSection v-if="kind !== 'channel'" :title="t('chat.recipients')" class="space-y-4">
              <UFormField :label="t('chat.recipientSearch')" name="recipientSearch" required :error="errorField === 'recipient' ? submitError : undefined">
                <USelectMenu
                  id="chat-recipient-search"
                  v-model:search-term="recipientQ"
                  :model-value="kind === 'group' ? selectedIds : selectedIds[0]"
                  :multiple="kind === 'group'"
                  :items="recipientItems"
                  value-key="value"
                  :ignore-filter="true"
                  :search-input="{ placeholder: t('chat.recipientSearch') }"
                  :placeholder="t('chat.recipientSearch')"
                  :loading="recipientsLoading"
                  :disabled="!hydrated || isPending"
                  class="w-full"
                  @update:model-value="setSelected"
                />
              </UFormField>
              <UAlert v-if="recipientsError" role="alert" color="error" variant="subtle" :title="t('chat.recipientsLoadFailed')">
                <template #actions>
                  <UButton type="button" color="neutral" variant="outline" size="xs" :disabled="!hydrated" :label="t('app.retry')" @click="recipientsQuery.refetch()" />
                </template>
              </UAlert>
              <ul v-if="selected.length" class="flex flex-wrap gap-2" :aria-label="t('chat.selected')">
                <li v-for="person in selected" :key="person.id">
                  <UBadge color="neutral" variant="subtle" size="lg" class="gap-1">
                    <UAvatar v-bind="avatarProps(person.name, person.id)" size="2xs" />
                    <span>{{ person.name }}</span>
                    <UButton type="button" color="neutral" variant="link" size="xs" square icon="i-lucide-x" :aria-label="t('chat.removeRecipient', { name: person.name })" :disabled="!hydrated" @click="removePerson(person.id)" />
                  </UBadge>
                </li>
              </ul>
            </SharedFormSection>
            <SharedFormSection v-if="kind !== 'direct'" :title="t(kind === 'channel' ? 'chat.channelName' : 'chat.groupName')" class="space-y-2">
              <UFormField :label="t(kind === 'channel' ? 'chat.channelName' : 'chat.groupName')" name="groupName" :required="kind === 'channel'" :error="errorField === 'name' ? submitError : undefined">
                <UInput id="chat-group-name" v-model="groupName" class="w-full" :placeholder="t(kind === 'channel' ? 'chat.channelNamePlaceholder' : 'chat.groupNamePlaceholder')" :disabled="!hydrated" />
              </UFormField>
            </SharedFormSection>
          </form>
        </div>
      </template>
      <template #composer>
        <div class="shrink-0 border-t-[1.5px] border-default p-4">
          <div class="mx-auto w-full max-w-xl">
            <SharedFormActions class="justify-end">
              <UButton type="button" color="neutral" variant="outline" :to="backTo" :disabled="!hydrated" :label="t('app.cancel')" />
              <UButton type="submit" form="chat-create-form" icon="i-lucide-plus" :disabled="!hydrated || isPending" :loading="isPending" :label="t(copy.submit)" />
            </SharedFormActions>
          </div>
        </div>
      </template>
    </SharedConversationLayout>
  </SharedPageContainer>
</template>

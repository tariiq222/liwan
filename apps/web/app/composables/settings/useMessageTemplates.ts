import { computed, toValue, type MaybeRefOrGetter } from 'vue'
import { useMutation, useQuery, useQueryClient } from '@tanstack/vue-query'
import {
  MessageTemplateListSchema,
  MessageTemplateSchema,
  MessageTemplateTestResultSchema,
  type MessageTemplate,
  type MessageTemplatePatch,
  type MessageTemplateReset,
  type MessageTemplateTest,
  type MessageTemplateVariable,
  type SmsMetrics,
} from '@liwan/contracts'

const ROUTE = '/api/v1/settings/message-templates'
const LIST_QUERY_PREFIX = ['settings', 'message-templates', 'list'] as const

const PLACEHOLDER_RE = /\{\{\s*([a-z][a-z0-9_]*)\s*\}\}/g
const RAW_BRACE_RE = /\{\{([^}]*)\}\}/g
const IDENTIFIER_RE = /^[a-z][a-z0-9_]*$/
const LINE_BREAK_RE = /[\r\n\v\f\x85\u2028\u2029]/

// GSM-7 basic and extension character sets matching `liwan_notify/models/message_template.py`.
const GSM7_BASIC =
  '@£$¥èéùìòÇ\nØø\rÅåΔ_ΦΓΛΩΠΨΣΘΞÆæßÉ !"#¤%&\'()*+,-./0123456789:;<=>?'
  + '¡ABCDEFGHIJKLMNOPQRSTUVWXYZÄÖÑÜ§¿abcdefghijklmnopqrstuvwxyzäöñüà'
const GSM7_EXTENSION = '^{}\\[~]|€\f'
const GSM7_BASIC_SET = new Set(GSM7_BASIC)
const GSM7_EXTENSION_SET = new Set(GSM7_EXTENSION)

export const messageTemplateKeys = {
  all: ['settings', 'message-templates'] as const,
  list: (app?: string) => ['settings', 'message-templates', 'list', app ?? ''] as const,
  detail: (key: string) => ['settings', 'message-templates', 'detail', key] as const,
}

const ERROR_KEYS: Record<string, string> = {
  conflict: 'settings.messageTemplates.errors.conflict',
  forbidden: 'settings.messageTemplates.errors.forbidden',
  not_found: 'settings.messageTemplates.errors.notFound',
  invalid: 'settings.messageTemplates.errors.invalid',
  no_sender: 'settings.messageTemplates.errors.noSender',
  mail_domain_unverified: 'settings.messageTemplates.errors.unverifiedDomain',
  mail_paused: 'settings.messageTemplates.errors.mailPaused',
  sms_unavailable: 'settings.messageTemplates.errors.smsUnavailable',
  no_default_sender: 'settings.messageTemplates.errors.noDefaultSender',
  sender_unavailable: 'settings.messageTemplates.errors.senderUnavailable',
  connection_disabled: 'settings.messageTemplates.errors.connectionDisabled',
  daily_limit_reached: 'settings.messageTemplates.errors.dailyLimit',
  tenant_read_only: 'settings.messageTemplates.errors.readOnly',
  demo_external_disabled: 'settings.messageTemplates.errors.demoDisabled',
}

/** Character and segment budget of an SMS body, matching `liwan_notify/models/message_template.py`. */
export function computeSmsMetrics(text: string): SmsMetrics {
  if (!text) {
    return { encoding: 'gsm7', chars: 0, segments: 0, per_segment: 160 }
  }
  let isGsm7 = true
  let septets = 0
  for (const char of text) {
    if (GSM7_BASIC_SET.has(char)) {
      septets += 1
    } else if (GSM7_EXTENSION_SET.has(char)) {
      septets += 2
    } else {
      isGsm7 = false
      break
    }
  }
  if (isGsm7) {
    if (septets <= 160) {
      return { encoding: 'gsm7', chars: septets, segments: 1, per_segment: 160 }
    }
    return { encoding: 'gsm7', chars: septets, segments: Math.ceil(septets / 153), per_segment: 153 }
  }
  const chars = text.length
  if (chars <= 70) {
    return { encoding: 'ucs2', chars, segments: 1, per_segment: 70 }
  }
  return { encoding: 'ucs2', chars, segments: Math.ceil(chars / 67), per_segment: 67 }
}

/** Substitute `{{name}}` placeholders in a single pass using sample values (no double interpolation). */
export function renderTemplatePreview(
  template: string,
  variables: readonly MessageTemplateVariable[],
  lang: 'ar' | 'en',
): string {
  if (!template) return ''
  const samples = new Map<string, string>()
  for (const variable of variables) {
    samples.set(variable.key, lang === 'ar' ? variable.sample_ar : variable.sample_en)
  }
  return template.replace(PLACEHOLDER_RE, (_match, key: string) => samples.get(key) ?? '')
}

/** Detect unknown placeholders, malformed `{{...}}` tokens, and stray `{{` / `}}` markers. */
export function findInvalidPlaceholders(text: string, allowedKeys: readonly string[]): string[] {
  if (!text) return []
  const allowed = new Set(allowedKeys)
  const invalid: string[] = []
  const seen = new Set<string>()
  const push = (marker: string) => {
    if (!seen.has(marker)) {
      seen.add(marker)
      invalid.push(marker)
    }
  }
  for (const match of text.matchAll(RAW_BRACE_RE)) {
    const rawInner = match[1] ?? ''
    const placeholder = rawInner.trim()
    if (rawInner.includes('\r') || rawInner.includes('\n') || !IDENTIFIER_RE.test(placeholder)) {
      push(`{{${rawInner}}}`)
    } else if (!allowed.has(placeholder)) {
      push(`{{${placeholder}}}`)
    }
  }
  const remainder = text.replace(RAW_BRACE_RE, '')
  if (remainder.includes('{{')) push('{{')
  if (remainder.includes('}}')) push('}}')
  return invalid
}

/** Whether `text` contains any RFC2822 or Unicode line break forbidden in email subjects. */
export function hasLineBreak(text: string): boolean {
  return LINE_BREAK_RE.test(text)
}

/** Locale key for a message-template API refusal, falling back by HTTP status then `errors.generic`. */
export function messageTemplateErrorKey(error: unknown): string {
  const status = (error as { status?: unknown } | null)?.status
  const code = (error as { code?: unknown } | null)?.code
  if (typeof code === 'string' && Object.hasOwn(ERROR_KEYS, code)) return ERROR_KEYS[code]!
  if (status === 409) return ERROR_KEYS.conflict!
  if (status === 403) return ERROR_KEYS.forbidden!
  if (status === 404) return ERROR_KEYS.not_found!
  if (status === 422) return ERROR_KEYS.invalid!
  if (status === 429) return ERROR_KEYS.daily_limit_reached!
  return 'errors.generic'
}

function templateRoute(key: MaybeRefOrGetter<string>): string {
  return `${ROUTE}/${encodeURIComponent(toValue(key).trim())}`
}

export function useMessageTemplates(
  app: MaybeRefOrGetter<string | undefined> = undefined,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const appFilter = computed(() => toValue(app)?.trim() || undefined)
  return useQuery({
    queryKey: computed(() => messageTemplateKeys.list(appFilter.value)),
    enabled: computed(() => Boolean(toValue(enabled))),
    queryFn: () => $api(ROUTE, {
      ...(appFilter.value ? { query: { app: appFilter.value } } : {}),
      schema: MessageTemplateListSchema,
    }),
    retry: false,
  })
}

export function useMessageTemplate(
  key: MaybeRefOrGetter<string>,
  enabled: MaybeRefOrGetter<boolean> = true,
) {
  const { $api } = useApi()
  const templateKey = computed(() => toValue(key).trim())
  return useQuery({
    queryKey: computed(() => messageTemplateKeys.detail(templateKey.value)),
    enabled: computed(() => Boolean(toValue(enabled)) && templateKey.value.length > 0),
    queryFn: () => $api(templateRoute(templateKey), { schema: MessageTemplateSchema }),
    retry: false,
  })
}

function useStoreTemplate() {
  const qc = useQueryClient()
  return async (template: MessageTemplate) => {
    const detailKey = messageTemplateKeys.detail(template.key)
    await qc.cancelQueries({ queryKey: detailKey, exact: true })
    qc.setQueryData(detailKey, template)
    await qc.invalidateQueries({ queryKey: LIST_QUERY_PREFIX })
    return template
  }
}

export function useUpdateMessageTemplate(key: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  const store = useStoreTemplate()
  return useMutation({
    mutationFn: async (body: MessageTemplatePatch) => store(await $api(
      templateRoute(key),
      { method: 'PATCH', body, schema: MessageTemplateSchema },
    )),
  })
}

export function useResetMessageTemplate(key: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  const store = useStoreTemplate()
  return useMutation({
    mutationFn: async (body: MessageTemplateReset) => store(await $api(
      `${templateRoute(key)}/reset`,
      { method: 'POST', body, schema: MessageTemplateSchema },
    )),
  })
}

export function useTestMessageTemplate(key: MaybeRefOrGetter<string>) {
  const { $api } = useApi()
  return useMutation({
    mutationFn: (body: MessageTemplateTest) => $api(
      `${templateRoute(key)}/test`,
      { method: 'POST', body, schema: MessageTemplateTestResultSchema },
    ),
  })
}

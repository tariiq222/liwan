import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import type { CrmIntake } from '@liwan/contracts'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import ar from '../../../../../i18n/locales/ar/crm.json'
import en from '../../../../../i18n/locales/en/crm.json'
import { ApiError } from '../../../../composables/useApi'
import * as intake from '../../../../utils/crmIntake'
import * as feedback from '../../../../utils/formFeedback'

const server: CrmIntake = {
  id: 4, name: 'Registration', active: true, mode: 'server', source_id: 2, source_name: 'Website', source_code: 'website',
  team_id: null, team_name: null, user_id: null, user_name: null, tag_ids: [], tags: [], dedup: 'email_or_phone',
  business_email_only: false, allow_sales_requests: true, submission_purpose: 'registration', human_check: 'off',
  human_check_available: false, turnstile_site_key: null, rate_limit_per_minute: 60, per_client_limit_per_minute: 5, revision: 1,
}

function messagesOf(value: object, prefix = ''): Record<string, string> {
  return Object.fromEntries(Object.entries(value).flatMap(([key, child]) => {
    const path = prefix ? `${prefix}.${key}` : key
    return typeof child === 'string' ? [[path, child]] : Object.entries(messagesOf(child, path))
  }))
}

async function form(record?: CrmIntake, hydrated = true, messages?: Record<string, string>) {
  const pass = Vue.defineComponent({ inheritAttrs: false, setup: (_, { attrs, slots }) => () => Vue.h('div', attrs, slots.default?.()) })
  const control = Vue.defineComponent({
    inheritAttrs: false,
    props: ['modelValue', 'disabled', 'items'],
    setup: (props, { attrs }) => () => Vue.h('fieldset', { ...attrs, disabled: props.disabled, 'data-value': props.modelValue }, (props.items ?? []).map((item: { label: string }) => Vue.h('span', item.label))),
  })
  const mutation = () => ({ isPending: Vue.ref(false) })
  return renderShared(resolve(import.meta.dirname, '../CrmIntakeForm.vue'), record ? { intake: record } : {}, {}, {
    hydrated, messages,
    globals: { reactive: Vue.reactive, useToast: () => ({ add() {} }) },
    modules: {
      '@/composables/useApi': { ApiError },
      '@/composables/crm/useCrmIntakes': { useCreateCrmIntake: mutation, usePatchCrmIntake: mutation },
      '@/composables/crm/useCrmLists': { useCrmSources: () => ({ data: Vue.ref({ items: [] }), isLoading: Vue.ref(false) }) },
      '@/composables/settings/useApprovalSettingsLock': { useApprovalSettingsLock: () => ({ locked: Vue.ref(false), reason: Vue.ref(null) }) },
      '@/utils/crmIntake': intake,
      '@/utils/formFeedback': feedback,
    },
    stubs: {
      ...Object.fromEntries(['UForm', 'UFormField', 'UInput', 'USelect', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedSettingRow', 'SharedFormActions', 'SharedPersonPicker'].map(tag => [tag, pass])),
      URadioGroup: control, USwitch: control,
    },
  })
}

const controlTag = (html: string, id: string) => html.match(new RegExp(`<fieldset[^>]*data-testid="${id}"[^>]*>`))?.[0] ?? ''

describe('CRM intake routing', () => {
  it('offers only eligible CRM agents as the intake owner', async () => {
    expect(await form()).toContain('endpoint="/api/v1/crm/agents"')
  })

  it.each([['Arabic', ar], ['English', en]] as const)('shows the saved purpose and explicit toggle semantics in %s', async (_, locale) => {
    const html = await form(server, true, messagesOf(locale))
    expect(html).toContain(locale.crm.settings.intakes.form.submissionPurpose)
    expect(html).toContain(locale.crm.settings.intakes.purpose.registration)
    expect(html).toContain(locale.crm.settings.intakes.form.salesRequestsLocked)
    expect(controlTag(html, 'crm-intake-purpose')).toContain('data-value="registration"')
    expect(controlTag(html, 'crm-intake-purpose')).not.toContain('disabled')
    expect(controlTag(html, 'crm-intake-sales-requests')).toContain('disabled')
  })

  it('keeps purpose read-only until server identity review is enabled', async () => {
    const general = { ...server, allow_sales_requests: false, submission_purpose: 'any' as const }
    expect(controlTag(await form(general), 'crm-intake-purpose')).toContain('disabled')
    const publicForm = { ...general, mode: 'web_form' as const, human_check: 'turnstile' as const }
    const html = await form(publicForm)
    expect(controlTag(html, 'crm-intake-purpose')).toContain('data-value="any"')
    expect(controlTag(html, 'crm-intake-purpose')).toContain('disabled')
    expect(html).not.toContain('data-testid="crm-intake-sales-requests"')
  })

  it('enables eligible purpose controls only after hydration', async () => {
    expect(controlTag(await form(server, false), 'crm-intake-purpose')).toContain('disabled')
    expect(controlTag(await form(server, true), 'crm-intake-purpose')).not.toContain('disabled')
  })
})

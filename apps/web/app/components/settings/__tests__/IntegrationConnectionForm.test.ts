import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'
import * as Vue from 'vue'
import { renderShared } from '@liwan/ui/test/helpers/renderShared'
import { ApiError } from '../../../composables/useApi'
import * as integrationLabels from '../../../utils/integrationLabels'
import * as integrationConnections from '../../../utils/integrationConnections'
import * as integrationGuide from '../../../utils/integrationGuide'
import { providers } from '../../../../stories/settings/integrationFixtures'

const component = resolve(import.meta.dirname, '../IntegrationConnectionForm.vue')
const root = resolve(import.meta.dirname, '../../../..')
const strings = JSON.parse(readFileSync(resolve(root, 'i18n/locales/en/integrations.json'), 'utf8')).integrations.field as Record<string, unknown>
const flatten = (value: Record<string, unknown>, prefix: string): Record<string, string> => Object.fromEntries(Object.entries(value).flatMap(([key, item]) =>
  typeof item === 'object' ? Object.entries(flatten(item as Record<string, unknown>, `${prefix}${key}.`)) : [[`${prefix}${key}`, String(item)]]))
const messages = flatten(strings, 'integrations.field.')

const passthrough = Vue.defineComponent({ inheritAttrs: false, setup(_, { attrs, slots }) { return () => Vue.h('div', attrs, slots.default?.()) } })
// The real field draws its label and description; the stub shows them so a test can read the wording.
const field = Vue.defineComponent({
  inheritAttrs: false,
  props: ['label', 'description', 'name'],
  setup(props, { slots }) { return () => Vue.h('div', { 'data-field': props.name }, [Vue.h('label', props.label), Vue.h('small', props.description), slots.default?.()]) },
})
const render = (code: string) => renderShared(component, { provider: providers.items.find(item => item.code === code), backTo: '/settings/apps/integrations' }, {}, {
  hydrated: true,
  messages,
  stubs: { ...Object.fromEntries(['UForm', 'UInput', 'SharedUnsavedChanges', 'SharedFormSection', 'SharedFormActions'].map(name => [name, passthrough])), UFormField: field },
  globals: { reactive: Vue.reactive, onBeforeUnmount: Vue.onBeforeUnmount },
  modules: {
    '@/composables/useIntegrationConnections': { useCreateIntegrationConnection: () => ({ isPending: Vue.ref(false), mutateAsync: async () => undefined }) },
    '@/composables/useApi': { ApiError },
    '@/utils/integrationLabels': integrationLabels,
    '@/utils/integrationConnections': integrationConnections,
    '@/utils/integrationGuide': integrationGuide,
  },
})
const fieldOf = (html: string, name: string) => {
  const [, label, hint] = html.match(new RegExp(`data-field="${name}"[^>]*><label>([^<]*)</label><small>([^<]*)</small>`))!
  return [label, hint].map(text => text!.replaceAll('&#39;', "'"))
}

describe('IntegrationConnectionForm account id wording', () => {
  it('words the account id field itself for Unifonic', async () => {
    const [label, hint] = fieldOf(await render('unifonic'), 'external_id')
    expect(label).toBe(messages['integrations.field.externalIdOf.unifonic'])
    expect(hint).toBe(messages['integrations.field.externalIdHintOf.unifonic'])
  })

  it('keeps the default wording for a provider without its own', async () => {
    const [label, hint] = fieldOf(await render('twilio'), 'external_id')
    expect(label).toBe(messages['integrations.field.externalId'])
    expect(hint).toBe(messages['integrations.field.externalIdHint'])
  })
})

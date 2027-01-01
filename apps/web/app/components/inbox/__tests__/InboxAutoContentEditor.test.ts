import * as Vue from 'vue'
import { expect, it, vi } from 'vitest'
import { mountScript } from './scriptHarness'
import { emptyAutoContentDraft, TWILIO_TEXT_MAX } from '../../../composables/inbox/inboxAutomation'
import { useInboxCatalogOpen } from '../../../composables/inbox/useInboxCatalog'
import { identity } from '../../../utils/__tests__/renderGated'

vi.stubGlobal('computed', Vue.computed)

function modes(kind: string, { retained = [] as string[], mode = 'text' } = {}) {
  vi.stubGlobal('useMe', () => ({ me: Vue.ref(identity(true, undefined, [], retained)) }))
  return mountScript(new URL('../InboxAutoContentEditor.vue', import.meta.url), {
    InboxCommerceContentEditor: {}, InboxInteractiveBuilder: {}, TWILIO_TEXT_MAX, useInboxCatalogOpen,
  }, { modelValue: { ...emptyAutoContentDraft(), mode }, kind, label: 'Reply', allowed: ['text', 'interactive', 'commerce'] }).state.modes
}

it('offers catalog content only on WhatsApp even when the tenant has the catalog feature', () => {
  expect(modes('tiktok')).toEqual(['text', 'interactive'])
  expect(modes('whatsapp')).toContain('commerce')
})

it('offers no catalog content while the catalog module is off, and keeps a stored one', () => {
  expect(modes('whatsapp', { retained: ['inbox.catalog'] })).toEqual(['text', 'interactive'])
  expect(modes('whatsapp', { retained: ['inbox.catalog'], mode: 'commerce' })).toContain('commerce')
})

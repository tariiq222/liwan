import * as Vue from 'vue'
import { expect, it } from 'vitest'
import { mountScript } from './scriptHarness'
import { emptyAutoContentDraft, TWILIO_TEXT_MAX } from '../../../composables/inbox/inboxAutomation'

it('offers catalog content only on WhatsApp even when the tenant has the catalog feature', () => {
  const mount = (kind: string) => mountScript(new URL('../InboxAutoContentEditor.vue', import.meta.url), {
    InboxCommerceContentEditor: {}, InboxInteractiveBuilder: {}, TWILIO_TEXT_MAX,
    useInboxCatalogEnabled: () => Vue.ref(true),
  }, { modelValue: emptyAutoContentDraft(), kind, label: 'Reply', allowed: ['text', 'interactive', 'commerce'], textMax: 4096 }).state
  expect(mount('tiktok').modes).toEqual(['text', 'interactive'])
  expect(mount('whatsapp').modes).toContain('commerce')
})

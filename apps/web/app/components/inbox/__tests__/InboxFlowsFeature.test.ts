import * as Vue from 'vue'
import { describe, expect, it } from 'vitest'
import * as interactive from '../../../composables/inbox/inboxInteractive'
import * as template from '../../../composables/inbox/inboxTemplate'
import { mountScript } from './scriptHarness'

const values = (list: Array<{ value: string }>) => list.map(item => item.value)

function builder(flowsOn: boolean) {
  return mountScript(new URL('../InboxInteractiveBuilder.vue', import.meta.url), {
    ...interactive, InboxFlowBubble: {}, useInboxFlow: () => ({ data: Vue.ref(null) }), useInboxFlowsEnabled: () => Vue.ref(flowsOn),
  }, { modelValue: interactive.emptyInteractiveDraft(), kind: 'whatsapp', formsAvailable: true })
}
function buttonsEditor(flowsOn: boolean) {
  return mountScript(new URL('../InboxTemplateButtonsEditor.vue', import.meta.url), {
    ...template, InboxFlowPicker: {}, useInboxFlowsEnabled: () => Vue.ref(flowsOn),
  }, { modelValue: [] })
}

describe('form choices follow the inbox.flows feature', () => {
  it('offers an interactive form only with the feature', () => {
    expect(values(builder(true).state.typeItems)).toContain('flow')
    expect(values(builder(false).state.typeItems)).not.toContain('flow')
  })

  it('offers and adds a template form button only with the feature', () => {
    const on = buttonsEditor(true)
    expect(on.state.kinds).toContain('flow')
    on.state.add('flow')
    expect(on.state.buttons).toHaveLength(1)

    const off = buttonsEditor(false)
    expect(off.state.kinds).not.toContain('flow')
    off.state.add('flow')
    expect(off.state.buttons).toEqual([])
  })
})

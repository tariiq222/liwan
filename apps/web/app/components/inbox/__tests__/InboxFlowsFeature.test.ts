import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { useInboxFlowsOpen } from '../../../composables/inbox/inboxFeatures'
import * as interactive from '../../../composables/inbox/inboxInteractive'
import * as template from '../../../composables/inbox/inboxTemplate'
import { identity } from '../../../utils/__tests__/renderGated'
import { mountScript, renderTemplate } from './scriptHarness'

// The real predicate under a real identity: a module switched off stays readable, which must not offer a form.
vi.stubGlobal('computed', Vue.computed)
const as = (me: ReturnType<typeof identity>) => vi.stubGlobal('useMe', () => ({ me: Vue.ref(me) }))
const ON = identity(true)
const OFF = identity(true, undefined, [], ['inbox.flows'])
const READER = identity(false)

const values = (list: Array<{ value: string }>) => list.map(item => item.value)
const builderFile = new URL('../InboxInteractiveBuilder.vue', import.meta.url)
const editorFile = new URL('../InboxTemplateButtonsEditor.vue', import.meta.url)

function builder(me: typeof ON, draft: Partial<interactive.InteractiveDraft> = {}, formsAvailable = true) {
  as(me)
  return mountScript(builderFile, {
    ...interactive, InboxFlowBubble: {}, InboxFlowPicker: {}, useInboxFlow: () => ({ data: Vue.ref(null) }), useInboxFlowsOpen,
  }, { modelValue: { ...interactive.emptyInteractiveDraft(), ...draft }, kind: 'whatsapp', formsAvailable })
}
function buttonsEditor(me: typeof ON, buttons: unknown[] = []) {
  as(me)
  return mountScript(editorFile, { ...template, InboxFlowPicker: {}, useInboxFlowsOpen }, { modelValue: buttons })
}

describe('form choices follow the inbox.flows module', () => {
  it('offers an interactive form only while the module is on', () => {
    expect(values(builder(ON).state.typeItems)).toContain('flow')
    expect(values(builder(OFF).state.typeItems)).not.toContain('flow')
  })

  it('keeps a stored form as it is while the module is off, says why, and offers it to no other message', async () => {
    const stored = { type: 'flow', flowId: 6, flowCta: 'Open' } as const
    const markup = async (me: typeof ON) => {
      const { state, props } = builder(me, stored)
      expect(state.draft).toMatchObject(stored)
      return renderTemplate(builderFile, state, props)
    }
    const off = await markup(OFF)
    expect(off).toContain('errors.codes.feature_not_included')
    expect(off).not.toContain('InboxFlowPicker')
    for (const me of [ON, READER]) {
      const on = await markup(me)
      expect(on).toContain('InboxFlowPicker')
      expect(on).not.toContain('errors.codes.feature_not_included')
    }
    const { state } = builder(OFF, stored)
    state.draft.type = 'list'
    expect(values(state.typeItems)).not.toContain('flow')
  })

  it('drops a form where the channel carries none', () => {
    expect(builder(ON, { type: 'flow' }, false).state.draft.type).toBe('buttons')
  })

  it('offers and adds a template form button only while the module is on', () => {
    const on = buttonsEditor(ON)
    expect(on.state.kinds).toContain('flow')
    on.state.add('flow')
    expect(on.state.buttons).toHaveLength(1)

    const off = buttonsEditor(OFF)
    expect(off.state.kinds).not.toContain('flow')
    off.state.add('flow')
    expect(off.state.buttons).toEqual([])
  })

  it('says why a stored form button cannot be saved without the module', async () => {
    const markup = (me: typeof ON) => {
      const { state, props } = buttonsEditor(me, [template.emptyButton('flow')])
      return renderTemplate(editorFile, state, props)
    }
    const off = await markup(OFF)
    expect(off).toContain('errors.codes.feature_not_included')
    expect(off).not.toContain('InboxFlowPicker')
    // A tenant that can only read has its modules, and is not told that one is off.
    for (const me of [ON, READER]) {
      const on = await markup(me)
      expect(on).not.toContain('errors.codes.feature_not_included')
      expect(on).toContain('InboxFlowPicker')
    }
  })
})

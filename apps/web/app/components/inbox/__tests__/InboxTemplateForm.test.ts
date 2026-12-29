import { readFileSync } from 'node:fs'
import { compileScript, parse } from '@vue/compiler-sfc'
import ts from 'typescript'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import type { InboxTemplate } from '@liwan/contracts'
import * as helpers from '../../../composables/inbox/inboxTemplate'
import { HEADER_MEDIA_ACCEPT } from '../../../composables/inbox/inboxTemplateSend'
import { inboxUploadProblem } from '../../../composables/inbox/inboxAttachments'
import { renderTemplate } from './scriptHarness'

const filename = new URL('../InboxTemplateForm.vue', import.meta.url).pathname
const STORED: InboxTemplate = {
  id: 3, name: 'reminder', language: 'ar', category: 'utility', status: 'rejected', status_reason: 'Meta says no', quality: 'unknown', header: null,
  body: 'Hi {{1}}', body_examples: ['Sara'], footer: null, buttons: [], add_security_recommendation: false, code_expiration_minutes: null, param_count: 1, editable: true, otp_button_text: null, supported: true,
}

// The component script is compiled and run against stubbed composables, as the other component tests do.
function mountForm(
  props: { template?: InboxTemplate; readonly?: boolean; twilio?: boolean; sideBySide?: boolean; activeStep?: 'identity' | 'content' | 'extras' } = {},
  saveImpl?: () => Promise<unknown>,
) {
  const script = compileScript(parse(readFileSync(filename, 'utf8'), { filename }).descriptor, { id: 'inbox-template-form' }).content
    .replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '').replace('export default', 'return')
  const save = vi.fn(saveImpl ?? (async (_input: { id?: number; body: unknown }) => ({ ...STORED, id: 9 })))
  const uploadSample = vi.fn(async (file: { name: string; type: string; size: number }) => ({ id: 21, name: file.name, mimetype: file.type, size: file.size }))
  const emitted: Array<[string, unknown]> = []
  const exposed: Record<string, unknown> = {}
  const bindings = {
    _defineComponent: Vue.defineComponent, _unref: Vue.unref, _useModel: Vue.useModel, ref: Vue.ref, reactive: Vue.reactive, computed: Vue.computed, watch: Vue.watch,
    useI18n: () => ({ t: (key: string) => key, locale: Vue.ref('en') }), useHydrated: () => Vue.ref(true),
    ...helpers, HEADER_MEDIA_ACCEPT, inboxUploadProblem,
    useSaveInboxTemplate: () => ({ mutateAsync: save, isPending: Vue.ref(false) }),
    useUploadInboxTemplateSample: () => ({ mutateAsync: uploadSample }),
  }
  const code = ts.transpileModule(script, { compilerOptions: { module: ts.ModuleKind.None, target: ts.ScriptTarget.ES2022 } }).outputText
  const component = new Function(...Object.keys(bindings), code)(...Object.values(bindings))
  const scope = Vue.effectScope()
  const reactiveProps = Vue.reactive({ channelId: 1, backTo: '/back', ...props })
  const state = Vue.proxyRefs(scope.run(() => component.setup(reactiveProps, {
    expose: (value?: Record<string, unknown>) => { if (value) Object.assign(exposed, value) },
    emit: (name: string, value: unknown) => { emitted.push([name, value]) },
  })))
  return { state, props: reactiveProps, exposed, save, uploadSample, emitted }
}

const fill = (state: ReturnType<typeof mountForm>['state']) => {
  state.draft.name = 'order_ready'
  state.draft.body = 'Hi {{1}}'
  state.draft.bodyExamples = ['Sara']
}

describe('InboxTemplateForm', () => {
  it('submits a Twilio text template with positional variables and an account-compatible language', async () => {
    const { state, save } = mountForm({ twilio: true })
    fill(state)
    await Vue.nextTick()
    expect(state.languageItems.some((item: { value: string }) => item.value === 'en_US')).toBe(false)
    expect(state.categoryItems.some((item: { value: string }) => item.value === 'authentication')).toBe(false)
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: undefined, body: expect.objectContaining({
      allow_category_change: false, body: 'Hi {{1}}', body_examples: ['Sara'],
    }) })
  })

  it('turns a typed name into a Meta name', () => {
    const { state } = mountForm()
    state.onName('Order Ready')
    expect(state.draft.name).toBe('order_ready')
  })

  it('adds the next variable and one example field for it', async () => {
    const { state } = mountForm()
    state.draft.body = 'Hi'
    state.addBodyVariable()
    state.addBodyVariable()
    await Vue.nextTick()
    expect(state.draft.body).toBe('Hi{{1}}{{2}}')
    expect(state.draft.bodyExamples).toEqual(['', ''])
    state.draft.body = 'Hi{{1}}'
    await Vue.nextTick()
    expect(state.draft.bodyExamples).toEqual([''])
  })

  it('shows the field errors only after the first attempt and sends nothing while invalid', async () => {
    const { state, save } = mountForm()
    expect(state.fieldError('name')).toBeUndefined()
    await state.submit()
    expect(save).not.toHaveBeenCalled()
    expect(state.fieldError('name')).toBe('inbox.templates.invalid.name')
    expect(state.fieldError('body')).toBe('inbox.templates.invalid.body')
  })

  it('saves a valid draft with the contract payload and announces the saved template', async () => {
    const { state, save, emitted } = mountForm()
    fill(state)
    await Vue.nextTick()
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: undefined, body: expect.objectContaining({ name: 'order_ready', category: 'utility', body: 'Hi {{1}}', body_examples: ['Sara'] }) })
    expect(emitted).toEqual([['saved', expect.objectContaining({ id: 9 })]])
    expect(state.dirty).toBe(false)
  })

  it('shows Meta\'s refusal with its own words, on its field, and keeps the draft', async () => {
    const { state, save } = mountForm()
    fill(state)
    await Vue.nextTick()
    save.mockRejectedValueOnce(Object.assign(new Error('Meta: not allowed'), { field: 'body' }))
    await state.submit()
    expect(state.serverError).toEqual({ field: 'body', message: 'Meta: not allowed' })
    expect(state.fieldError('body')).toBe('Meta: not allowed')
    expect(state.draft.body).toBe('Hi {{1}}')
    await state.submit()
    expect(state.serverError).toBeNull()
  })

  it('uploads the sample file of a media header and resets it when the header type changes', async () => {
    const { state, uploadSample } = mountForm()
    state.draft.headerKind = 'image'
    await Vue.nextTick()
    const input = (name: string, type: string, size: number) => ({ target: { files: [{ name, type, size }], value: 'a' } }) as unknown as Event
    await state.onSamplePicked(input('big.png', 'image/png', 6 * 1048576))
    expect(uploadSample).not.toHaveBeenCalled()
    expect(state.sampleState.error).toBe('inbox.composer.upload.tooLarge')
    await state.onSamplePicked(input('a.png', 'image/png', 2048))
    expect(state.draft.headerSample).toMatchObject({ id: 21, name: 'a.png' })
    expect(state.sampleState.error).toBe('')
    state.draft.headerKind = 'video'
    await Vue.nextTick()
    expect(state.draft.headerSample).toBeNull()
  })

  it('shows a failed sample upload instead of attaching it', async () => {
    const { state, uploadSample } = mountForm()
    state.draft.headerKind = 'document'
    uploadSample.mockRejectedValueOnce(new Error('Meta app id missing'))
    await state.onSamplePicked({ target: { files: [{ name: 'a.pdf', type: 'application/pdf', size: 10 }], value: 'a' } } as unknown as Event)
    expect(state.sampleState.error).toBe('Meta app id missing')
    expect(state.draft.headerSample).toBeNull()
    expect(state.sampleState.uploading).toBe(false)
  })

  it('edits a stored template: name and language are fixed, nothing changed means nothing to save, a change patches by id', async () => {
    const { state, save } = mountForm({ template: STORED })
    expect(state.editing).toBe(true)
    expect(state.dirty).toBe(false)
    state.draft.body = 'Hello {{1}}'
    expect(state.dirty).toBe(true)
    await state.submit()
    expect(save).toHaveBeenCalledWith({ id: 3, body: expect.objectContaining({ name: 'reminder', language: 'ar', body: 'Hello {{1}}' }) })
  })

  it('locks the category of an approved template and every field of a read-only one', async () => {
    expect(mountForm({ template: { ...STORED, status: 'approved' } }).state.categoryLocked).toBe(true)
    expect(mountForm({ template: STORED }).state.categoryLocked).toBe(false)
    const locked = mountForm({ template: STORED, readonly: true })
    expect(locked.state.off).toBe(true)
    locked.state.draft.body = 'changed'
    await locked.state.submit()
    expect(locked.save).not.toHaveBeenCalled()
    expect(locked.state.dirty).toBe(false)
  })

  it('is read-only for a template LiwanOS cannot fill, even when Meta would take an edit', async () => {
    const { state, save } = mountForm({ template: { ...STORED, supported: false }, readonly: true })
    expect(state.off).toBe(true)
    await state.submit()
    expect(save).not.toHaveBeenCalled()
  })

  it('says why a template takes no edit only when the template itself is the reason', () => {
    const reason = (template: Partial<InboxTemplate>, twilio = false) => mountForm({ template: { ...STORED, ...template }, readonly: true, twilio }).state.readonlyReason
    expect(reason({})).toBeUndefined()
    expect(reason({ editable: false })).toBe('inbox.templates.readonlyDescription')
    expect(reason({ supported: false, editable: false })).toBe('inbox.templates.unsupportedDescription')
    expect(reason({}, true)).toBe('inbox.settings.channels.twilio.templateReadOnly')
  })

  it('previews an authentication draft instead of the standard fields', () => {
    const { state } = mountForm()
    state.draft.category = 'authentication'
    expect(state.standard).toBe(false)
    expect(state.preview.buttons).toEqual([{ type: 'copy_code', text: 'inbox.templates.auth.copyCode' }])
    expect(state.preview.body).toContain('inbox.templates.auth.previewBody')
  })

  describe('stepped mode', () => {
    const stepTag = (markup: string, step: 'identity' | 'content' | 'extras') =>
      markup.match(new RegExp(`<div[^>]*data-testid="inbox-template-step-${step}"[^>]*>`))?.[0] ?? ''

    it('renders 3 steps for Meta standard templates and keeps full-page mode unchanged when activeStep is omitted', async () => {
      for (const activeStep of ['identity', 'content', 'extras'] as const) {
        const { state } = mountForm({ activeStep, sideBySide: true })
        const markup = await renderTemplate(new URL('../InboxTemplateForm.vue', import.meta.url), state, { channelId: 1, backTo: '/back', sideBySide: true, activeStep })
        for (const step of ['identity', 'content', 'extras'] as const) {
          const tag = stepTag(markup, step)
          expect(tag, `${activeStep} -> ${step}`).toContain(`data-testid="inbox-template-step-${step}"`)
          if (step === activeStep) expect(tag, `${activeStep} -> ${step}`).not.toContain('display:none')
          else expect(tag, `${activeStep} -> ${step}`).toContain('display:none')
        }
        if (activeStep === 'identity') {
          expect(markup).not.toContain('data-testid="inbox-template-prev"')
          expect(markup).toContain('data-testid="inbox-template-next"')
          expect(markup).not.toContain('data-testid="inbox-template-submit"')
        } else if (activeStep === 'content') {
          expect(markup).toContain('data-testid="inbox-template-prev"')
          expect(markup).toContain('data-testid="inbox-template-next"')
          expect(markup).not.toContain('data-testid="inbox-template-submit"')
        } else {
          expect(markup).toContain('data-testid="inbox-template-prev"')
          expect(markup).not.toContain('data-testid="inbox-template-next"')
          expect(markup).toContain('data-testid="inbox-template-submit"')
        }
      }

      const { state } = mountForm({ template: STORED })
      const fullMarkup = await renderTemplate(new URL('../InboxTemplateForm.vue', import.meta.url), state, { channelId: 1, template: STORED, backTo: '/back' })
      for (const step of ['identity', 'content', 'extras'] as const) {
        expect(stepTag(fullMarkup, step)).not.toContain('display:none')
      }
      expect(fullMarkup).not.toContain('data-testid="inbox-template-next"')
      expect(fullMarkup).toContain('data-testid="inbox-template-submit"')
    })

    it('uses 2 steps (identity -> content) for Twilio and Meta authentication templates', async () => {
      const twilioForm = mountForm({ twilio: true, activeStep: 'content' })
      expect(twilioForm.state.lastStep).toBe('content')
      const twilioMarkup = await renderTemplate(new URL('../InboxTemplateForm.vue', import.meta.url), twilioForm.state, { channelId: 1, backTo: '/back', twilio: true, activeStep: 'content' })
      expect(twilioMarkup).not.toContain('data-testid="inbox-template-step-extras"')
      expect(twilioMarkup).toContain('data-testid="inbox-template-submit"')
      expect(twilioMarkup).not.toContain('data-testid="inbox-template-next"')

      const authForm = mountForm({ activeStep: 'content' })
      authForm.state.draft.category = 'authentication'
      expect(authForm.state.lastStep).toBe('content')
      const authMarkup = await renderTemplate(new URL('../InboxTemplateForm.vue', import.meta.url), authForm.state, { channelId: 1, backTo: '/back', activeStep: 'content' })
      expect(authMarkup).not.toContain('data-testid="inbox-template-step-extras"')
      expect(authMarkup).toContain('data-testid="inbox-template-submit"')
    })

    it('validates identity without tripping content errors prematurely', () => {
      const { state } = mountForm({ activeStep: 'identity' })
      expect(state.validateStep('identity')).toBe(false)
      expect(state.fieldError('name')).toBe('inbox.templates.invalid.name')
      expect(state.fieldError('body')).toBeUndefined()

      state.draft.name = 'order_ready'
      expect(state.validateStep('identity')).toBe(true)
    })

    it('advances via next on non-last steps and submits on last step', async () => {
      const { state, props, save, emitted } = mountForm({ activeStep: 'identity' })
      fill(state)
      await Vue.nextTick()

      await state.onFormSubmit()
      expect(save).not.toHaveBeenCalled()
      expect(emitted).toEqual([['next', undefined]])

      props.activeStep = 'content'
      await state.onFormSubmit()
      expect(save).not.toHaveBeenCalled()
      expect(emitted).toEqual([['next', undefined], ['next', undefined]])

      props.activeStep = 'extras'
      await state.onFormSubmit()
      expect(save).toHaveBeenCalledOnce()
      expect(emitted).toContainEqual(['saved', expect.objectContaining({ id: 9 })])
    })

    it('emits error-step for server field errors and keeps the top-level error alert outside v-show blocks', async () => {
      const nameRefusal = Object.assign(new Error('Duplicate name'), { field: 'name' })
      const nameCase = mountForm({ activeStep: 'extras' }, async () => { throw nameRefusal })
      fill(nameCase.state)
      await Vue.nextTick()
      await nameCase.state.submit()
      expect(nameCase.emitted).toEqual([['error-step', 'identity']])
      const markup = await renderTemplate(new URL('../InboxTemplateForm.vue', import.meta.url), nameCase.state, { channelId: 1, backTo: '/back', activeStep: 'identity' })
      expect(markup).toContain('data-testid="inbox-template-server-error"')
      expect(markup.indexOf('data-testid="inbox-template-server-error"')).toBeLessThan(markup.indexOf('data-testid="inbox-template-step-identity"'))

      const sampleRefusal = Object.assign(new Error('Bad header sample'), { field: 'example_attachment_id' })
      const sampleCase = mountForm({ activeStep: 'extras' }, async () => { throw sampleRefusal })
      fill(sampleCase.state)
      await Vue.nextTick()
      await sampleCase.state.submit()
      expect(sampleCase.emitted).toEqual([['error-step', 'content']])
    })
  })
})

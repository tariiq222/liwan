import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { compileScript, parse } from '@vue/compiler-sfc'
import * as Vue from 'vue'
import ts from 'typescript'
import { afterEach, describe, expect, it, vi } from 'vitest'
import type { LoginChannels, LoginCodeSent } from '@liwan/contracts'
import { DEFAULT_STUBS, renderShared } from '../../../../../../packages/ui/test/helpers/renderShared'

const component = resolve(import.meta.dirname, '../LoginCodeStep.vue')
const transpile = (s: string) => ts.transpileModule(s, { compilerOptions: { target: ts.ScriptTarget.ES2020, module: ts.ModuleKind.None } }).outputText
const stripImports = (s: string) => s.replace(/^import\s[\s\S]*?from\s*['"][^'"]+['"];?\s*$/gm, '')

afterEach(() => { vi.unstubAllGlobals() })

const channels: LoginChannels = { channels: ['sms', 'email'], sms_available: true, has_mobile: true, has_email: true }
const sent: LoginCodeSent = { channel: 'email', destination: 's***@example.test', resend_after: 60 }

const passthrough = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => Vue.h(tag, attrs, slots.default?.()) },
})

/** The Nuxt UI primitives this screen renders; a button keeps its label so the test can read it. */
const stubs = {
  ...DEFAULT_STUBS,
  UButton: Vue.defineComponent({
    inheritAttrs: false,
    props: { label: String, disabled: Boolean },
    setup(props, { attrs }) {
      return () => Vue.h('button', { ...attrs, disabled: props.disabled }, props.label)
    },
  }),
  UForm: passthrough('form'),
  UFormField: passthrough('div'),
  UInput: passthrough('input'),
  UCheckbox: passthrough('span'),
  'i18n-t': Vue.defineComponent({
    inheritAttrs: false,
    props: { keypath: String, tag: { type: String, default: 'span' } },
    setup(props, { slots }) {
      return () => Vue.h(props.tag, { 'data-keypath': props.keypath }, [props.keypath, ' ', ...(slots.destination?.() ?? [])])
    },
  }),
  // The shared channel control is a pill group of buttons; the test reads its items as the choices on offer.
  SharedSegmentedControl: Vue.defineComponent({
    inheritAttrs: false,
    props: { modelValue: String, items: Array, label: String, disabled: Boolean },
    setup(props) {
      return () => Vue.h('div', { role: 'radiogroup', 'aria-label': props.label }, (props.items as { value: string, label: string, testId: string }[])
        .map(item => Vue.h('button', { role: 'radio', 'aria-checked': item.value === props.modelValue, 'data-testid': item.testId }, item.label)))
    },
  }),
}

/** The screen's own helpers, as the real modules behind its two relative imports. */
const flow = { ...(await import('../loginFlow')), ...(await import('../useResendWait')) }

function render(props: Record<string, unknown>) {
  return renderShared(component, props, {}, {
    modules: { './loginFlow': flow, './useResendWait': flow },
    stubs,
    messages: {
      'auth.codeSentToEmail': 'We sent a 6-digit code to your email {destination}',
      'auth.codeSentToSms': 'We sent a 6-digit code to your phone {destination}',
      'auth.resendIn': 'You can resend in {seconds} seconds',
      'auth.resendReady': 'No code yet? Resend it',
    },
    // The template unwraps its own refs, which the shared helper does not preinstall.
    globals: { unref: Vue.unref },
  })
}

describe('the code step', () => {
  it('offers SMS only when the tenant configured a provider, hides a single-channel selector, and says why SMS is missing', async () => {
    const withSms = await render({ channels, channel: 'sms', sent: null, wait: null, pending: false, error: null })
    expect(withSms).toContain('login-channel-sms')
    expect(withSms).toContain('login-channel-email')
    expect(withSms).not.toContain('auth.smsUnavailable')

    const emailOnly = await render({ channels: { ...channels, channels: ['email'], sms_available: false }, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(emailOnly).not.toContain('login-channel-sms')
    expect(emailOnly).not.toContain('login-channel-email')
    expect(emailOnly).toContain('auth.smsUnavailable')
  })

  it('hides the channel selector when only one usable channel exists for the account', async () => {
    const html = await render({ channels: { ...channels, has_mobile: false }, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(html).not.toContain('login-channel-sms')
    expect(html).not.toContain('login-channel-email')
  })

  it('shows no code field before a code went out, then the server-masked destination inside bdi ltr and the digit field', async () => {
    const before = await render({ channels, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(before).not.toContain('login-code')
    expect(before).toContain('auth.sendCode')

    const after = await render({ channels, channel: 'email', sent, wait: { seconds: 60 }, pending: false, error: null })
    expect(after).toContain('<bdi dir="ltr"')
    expect(after).toContain('s***@example.test')
    expect(after).toContain('login-code')
    expect(after).toContain('autocomplete="one-time-code"')
    expect(after).toContain('maxlength="12"')
    expect(after).toContain('dir="ltr"')
    expect(after).toContain('inputmode="numeric"')
    // Submit button is enabled after hydration so clicking submits and reveals inline validation errors.
    expect(after).not.toMatch(/<button[^>]*type="submit"[^>]*disabled/)
  })

  it('keeps the resend disabled for the whole server wait and announces only that it is ready', async () => {
    const html = await render({ channels, channel: 'email', sent, wait: { seconds: 60 }, pending: false, error: null })
    // The wait comes from the server's `resend_after`, and the button cannot overtake it.
    expect(html).toContain('You can resend in 60 seconds')
    expect(html).toMatch(/<button[^>]*data-testid="login-send"[^>]*disabled/)
    // One polite live region carries both the count and the moment a resend becomes possible.
    expect(html).toMatch(/<p[^>]*role="status"[^>]*aria-live="polite"[^>]*data-testid="login-resend-wait"/)
  })

  it('shows the refusal it was given, never its own wording', async () => {
    const html = await render({ channels, channel: 'email', sent, wait: { seconds: 0 }, pending: false, error: 'رمز التحقق غير صحيح أو انتهت صلاحيته' })
    expect(html).toContain('role="alert"')
    expect(html).toContain('رمز التحقق غير صحيح أو انتهت صلاحيته')
  })

  it('offers one labelled way back to the password step', async () => {
    const html = await render({ channels, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(html).toContain('data-testid="login-another"')
    expect(html).toContain('auth.useAnotherAccount')
  })

  it('focuses #login-code only after pending clears so auto-sent inputs are no longer disabled', async () => {
    const input = { disabled: true, focus: vi.fn() }
    vi.stubGlobal('document', { getElementById: (id: string) => (id === 'login-code' ? input : null) })

    const descriptor = parse(readFileSync(component, 'utf8'), { filename: component }).descriptor
    const script = stripImports(compileScript(descriptor, { id: 'login-code-step-focus' }).content).replace('export default', 'return')
    const mounted: Array<() => Promise<void> | void> = []
    const bindings = {
      ...flow,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch,
      nextTick: Vue.nextTick, onMounted: (fn: () => Promise<void> | void) => mounted.push(fn),
      useI18n: () => ({ t: (key: string) => key }),
      useHydrated: () => Vue.ref(true),
    }
    const comp = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
    const props = Vue.reactive({ channels, channel: 'email' as const, sent: null as LoginCodeSent | null, wait: null as { seconds: number } | null, pending: true, error: null as string | null })
    comp.setup(props, { emit: () => {}, expose: () => {} })

    // Single-channel auto-send sets `sent` while `pending` is still true (input is disabled).
    props.sent = sent
    await Vue.nextTick()
    await Vue.nextTick()
    expect(input.focus).not.toHaveBeenCalled()

    // Once `submit()` finishes (`pending` becomes false and input is enabled), focus runs once.
    input.disabled = false
    props.pending = false
    await Vue.nextTick()
    await Vue.nextTick()
    expect(input.focus).toHaveBeenCalledTimes(1)

    // Subsequent `pending` toggles without a new `sent` (e.g. failed verify) do not steal focus again.
    props.pending = true
    await Vue.nextTick()
    props.pending = false
    await Vue.nextTick()
    await Vue.nextTick()
    expect(input.focus).toHaveBeenCalledTimes(1)

    // Direct mount with `sent` already present and `pending === false` focuses on mount.
    input.focus.mockClear()
    const mountedDirect: Array<() => Promise<void> | void> = []
    const compDirect = new Function(...Object.keys(bindings), transpile(script))(...Object.values({
      ...bindings,
      onMounted: (fn: () => Promise<void> | void) => mountedDirect.push(fn),
    }))
    compDirect.setup(Vue.reactive({ channels, channel: 'email' as const, sent, wait: null, pending: false, error: null }), { emit: () => {}, expose: () => {} })
    await mountedDirect[0]!()
    expect(input.focus).toHaveBeenCalledTimes(1)
  })

  it('spins only the button that was clicked while a request is in flight', async () => {
    const descriptor = parse(readFileSync(component, 'utf8'), { filename: component }).descriptor
    const script = stripImports(compileScript(descriptor, { id: 'login-code-step-loading' }).content).replace('export default', 'return')
    const bindings = {
      ...flow,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch,
      nextTick: Vue.nextTick, onMounted: () => {},
      useI18n: () => ({ t: (key: string) => key }),
      useHydrated: () => Vue.ref(true),
    }
    const comp = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
    const props = Vue.reactive({ channels, channel: 'email' as const, sent, wait: null as { seconds: number } | null, pending: false, error: null as string | null })
    const state = comp.setup(props, { emit: () => {}, expose: () => {} })
    const read = (key: string) => Vue.unref(state[key])
    const verifySpin = () => read('verifying')
    const sendSpin = () => read('sending')

    props.pending = true
    await Vue.nextTick()
    expect([verifySpin(), sendSpin()]).toEqual([false, false])

    props.pending = false
    await Vue.nextTick()
    state.code.value = '123456'
    state.submit()
    props.pending = true
    await Vue.nextTick()
    expect([verifySpin(), sendSpin()]).toEqual([true, false])

    // Once the request settles, a later parent-driven `pending` must not re-spin the previous button.
    props.pending = false
    await Vue.nextTick()
    props.pending = true
    await Vue.nextTick()
    expect([verifySpin(), sendSpin()]).toEqual([false, false])

    props.pending = false
    await Vue.nextTick()
    state.send()
    props.pending = true
    await Vue.nextTick()
    expect([verifySpin(), sendSpin()]).toEqual([false, true])

    props.pending = false
    await Vue.nextTick()
    props.pending = true
    await Vue.nextTick()
    expect([verifySpin(), sendSpin()]).toEqual([false, false])

    // Switching channels clears any pending button action.
    props.pending = false
    await Vue.nextTick()
    state.send()
    state.choose('sms')
    props.pending = true
    await Vue.nextTick()
    expect([verifySpin(), sendSpin()]).toEqual([false, false])
  })
})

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
const sentEmail: LoginCodeSent = { channel: 'email', destination: 's***@example.test', resend_after: 60 }
const sentSms: LoginCodeSent = { channel: 'sms', destination: '***011', resend_after: 60 }

const passthrough = (tag: string) => Vue.defineComponent({
  inheritAttrs: false,
  setup(_, { attrs, slots }) { return () => Vue.h(tag, attrs, slots.default?.()) },
})

/** The Nuxt UI primitives this screen renders; buttons keep their label and click handler so tests can inspect and invoke them. */
function makeStubs(clicks?: Map<string, () => void>) {
  return {
    ...DEFAULT_STUBS,
    UButton: Vue.defineComponent({
      inheritAttrs: false,
      props: { label: String, disabled: Boolean },
      setup(props, { attrs }) {
        return () => {
          if (clicks && typeof attrs['data-testid'] === 'string' && typeof attrs.onClick === 'function') {
            clicks.set(attrs['data-testid'], attrs.onClick as () => void)
          }
          return Vue.h('button', { ...attrs, disabled: props.disabled }, props.label)
        }
      },
    }),
    UForm: passthrough('form'),
    UFormField: passthrough('div'),
    UInput: passthrough('input'),
    UCheckbox: passthrough('span'),
    URadioGroup: Vue.defineComponent({
      inheritAttrs: false,
      props: { modelValue: String, items: Array, legend: String, variant: String, disabled: Boolean },
      setup(props, { slots }) {
        return () => Vue.h('fieldset', { role: 'radiogroup', 'data-variant': props.variant, 'aria-label': props.legend }, [
          props.legend ? Vue.h('legend', props.legend) : null,
          ...((props.items as { value: string, label: string, description?: string, icon?: string, testId?: string }[]) ?? []).map(item =>
            Vue.h('label', { 'data-selected': item.value === props.modelValue ? 'true' : 'false' }, [
              Vue.h('input', { type: 'radio', value: item.value, checked: item.value === props.modelValue, disabled: props.disabled }),
              slots.label ? slots.label({ item, modelValue: props.modelValue }) : item.label,
              slots.description ? slots.description({ item, modelValue: props.modelValue }) : item.description,
            ]),
          ),
        ])
      },
    }),
  }
}

/** The screen's own helpers, as the real modules behind its two relative imports. */
const flow = { ...(await import('../loginFlow')), ...(await import('../useResendWait')) }

function render(props: Record<string, unknown>, clicks?: Map<string, () => void>) {
  return renderShared(component, props, {}, {
    modules: { './loginFlow': flow, './useResendWait': flow },
    stubs: makeStubs(clicks),
    messages: {
      'auth.resendIn': 'You can resend in {seconds} seconds',
      'auth.resendReady': 'No code yet? Resend it',
    },
    // The template unwraps its own refs, which the shared helper does not preinstall.
    globals: { unref: Vue.unref },
  })
}

describe('the code step', () => {
  it('renders two radio cards with icons, titles and descriptions before sending, and says why SMS is missing when unavailable', async () => {
    const withSms = await render({ channels, channel: 'sms', sent: null, wait: null, pending: false, error: null })
    expect(withSms).toContain('data-variant="card"')
    expect(withSms).toContain('auth.channelTitle')
    expect(withSms).toContain('login-channel-sms')
    expect(withSms).toContain('login-channel-email')
    expect(withSms).toContain('i-lucide-message-square-text')
    expect(withSms).toContain('i-lucide-mail')
    expect(withSms).toContain('auth.channelSmsOption')
    expect(withSms).toContain('auth.channelSmsHint')
    expect(withSms).toContain('auth.channelEmailOption')
    expect(withSms).toContain('auth.channelEmailHint')
    expect(withSms).not.toContain('login-switch-channel')
    expect(withSms).not.toContain('auth.smsUnavailable')

    const emailOnly = await render({ channels: { ...channels, channels: ['email'], sms_available: false }, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(emailOnly).not.toContain('login-channel-sms')
    expect(emailOnly).not.toContain('login-channel-email')
    expect(emailOnly).not.toContain('login-switch-channel')
    expect(emailOnly).toContain('auth.smsUnavailable')
  })

  it('names the selected channel on the primary send button before a code is sent', async () => {
    const smsSelected = await render({ channels, channel: 'sms', sent: null, wait: null, pending: false, error: null })
    expect(smsSelected).toContain('auth.sendCodeToSms')
    expect(smsSelected).not.toContain('auth.sendCodeToEmail')

    const emailSelected = await render({ channels, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(emailSelected).toContain('auth.sendCodeToEmail')
    expect(emailSelected).not.toContain('auth.sendCodeToSms')
  })

  it('hides the cards and switch link when only one usable channel exists for the account', async () => {
    const before = await render({ channels: { ...channels, has_mobile: false }, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(before).not.toContain('login-channel-sms')
    expect(before).not.toContain('login-channel-email')
    expect(before).not.toContain('login-switch-channel')

    const after = await render({ channels: { ...channels, has_mobile: false }, channel: 'email', sent: sentEmail, wait: { seconds: 60 }, pending: false, error: null })
    expect(after).not.toContain('login-channel-sms')
    expect(after).not.toContain('login-channel-email')
    expect(after).not.toContain('login-switch-channel')
  })

  it('hides the cards and shows the destination, code field and switch link after a code goes out', async () => {
    const before = await render({ channels, channel: 'email', sent: null, wait: null, pending: false, error: null })
    expect(before).not.toContain('login-code')
    expect(before).toContain('auth.sendCodeToEmail')

    const afterEmail = await render({ channels, channel: 'email', sent: sentEmail, wait: { seconds: 60 }, pending: false, error: null })
    expect(afterEmail).not.toContain('login-channel-sms')
    expect(afterEmail).not.toContain('login-channel-email')
    expect(afterEmail).not.toContain('data-variant="card"')
    expect(afterEmail).toContain('<bdi dir="ltr"')
    expect(afterEmail).toContain('s***@example.test')
    expect(afterEmail).toContain('login-code')
    expect(afterEmail).toContain('autocomplete="one-time-code"')
    expect(afterEmail).toContain('maxlength="12"')
    expect(afterEmail).toContain('dir="ltr"')
    expect(afterEmail).toContain('inputmode="numeric"')
    expect(afterEmail).toContain('auth.resendCode')
    expect(afterEmail).toContain('data-testid="login-switch-channel"')
    expect(afterEmail).toContain('auth.switchChannelSms')
    expect(afterEmail).not.toContain('auth.switchChannelEmail')
    // Submit button is enabled after hydration so clicking submits and reveals inline validation errors.
    expect(afterEmail).not.toMatch(/<button[^>]*type="submit"[^>]*disabled/)

    const afterSms = await render({ channels, channel: 'sms', sent: sentSms, wait: { seconds: 60 }, pending: false, error: null })
    expect(afterSms).not.toContain('login-channel-sms')
    expect(afterSms).not.toContain('login-channel-email')
    expect(afterSms).toContain('data-testid="login-switch-channel"')
    expect(afterSms).toContain('auth.switchChannelEmail')
    expect(afterSms).not.toContain('auth.switchChannelSms')
  })

  it('emits select with the other channel and never send when clicking the switch link', async () => {
    for (const [channel, sent, expected] of [
      ['sms', sentSms, 'email'],
      ['email', sentEmail, 'sms'],
    ] as const) {
      const clicks = new Map<string, () => void>()
      const onSelect = vi.fn()
      const onSend = vi.fn()
      await render({ channels, channel, sent, wait: { seconds: 60 }, pending: false, error: null, onSelect, onSend }, clicks)
      const switchClick = clicks.get('login-switch-channel')
      expect(switchClick).toBeTypeOf('function')
      switchClick!()
      expect(onSelect).toHaveBeenCalledTimes(1)
      expect(onSelect).toHaveBeenCalledWith(expected)
      expect(onSend).not.toHaveBeenCalled()
    }
  })

  it('keeps the resend disabled for the whole server wait and announces only that it is ready', async () => {
    const html = await render({ channels, channel: 'email', sent: sentEmail, wait: { seconds: 60 }, pending: false, error: null })
    // The wait comes from the server's `resend_after`, and the button cannot overtake it.
    expect(html).toContain('You can resend in 60 seconds')
    expect(html).toMatch(/<button[^>]*data-testid="login-send"[^>]*disabled/)
    // One polite live region carries both the count and the moment a resend becomes possible.
    expect(html).toMatch(/<p[^>]*role="status"[^>]*aria-live="polite"[^>]*data-testid="login-resend-wait"/)
  })

  it('shows the refusal it was given, never its own wording', async () => {
    const html = await render({ channels, channel: 'email', sent: sentEmail, wait: { seconds: 0 }, pending: false, error: 'رمز التحقق غير صحيح أو انتهت صلاحيته' })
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
    props.sent = sentEmail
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
    compDirect.setup(Vue.reactive({ channels, channel: 'email' as const, sent: sentEmail, wait: null, pending: false, error: null }), { emit: () => {}, expose: () => {} })
    await mountedDirect[0]!()
    expect(input.focus).toHaveBeenCalledTimes(1)
  })

  it('moves focus to the checked card when a channel switch brings the cards back, not when they first appear', async () => {
    const radio = { disabled: false, focus: vi.fn() }
    const querySelector = vi.fn(() => radio)
    vi.stubGlobal('document', { querySelector, getElementById: () => null })

    const descriptor = parse(readFileSync(component, 'utf8'), { filename: component }).descriptor
    const script = stripImports(compileScript(descriptor, { id: 'login-code-step-cards-focus' }).content).replace('export default', 'return')
    const mounted: Array<() => Promise<void> | void> = []
    const bindings = {
      ...flow,
      _defineComponent: Vue.defineComponent, computed: Vue.computed, ref: Vue.ref, watch: Vue.watch,
      nextTick: Vue.nextTick, onMounted: (fn: () => Promise<void> | void) => mounted.push(fn),
      useI18n: () => ({ t: (key: string) => key }),
      useHydrated: () => Vue.ref(true),
    }
    const comp = new Function(...Object.keys(bindings), transpile(script))(...Object.values(bindings))
    const props = Vue.reactive({ channels, channel: 'email' as 'sms' | 'email', sent: null as LoginCodeSent | null, wait: null as { seconds: number } | null, pending: false, error: null as string | null })
    comp.setup(props, { emit: () => {}, expose: () => {} })

    await mounted[0]!()
    await Vue.nextTick()
    expect(radio.focus).not.toHaveBeenCalled()

    props.sent = sentEmail
    await Vue.nextTick()
    props.pending = true
    props.channel = 'sms'
    props.sent = null
    await Vue.nextTick()
    await Vue.nextTick()
    expect(radio.focus).not.toHaveBeenCalled()

    props.pending = false
    await Vue.nextTick()
    await Vue.nextTick()
    expect(radio.focus).toHaveBeenCalledTimes(1)
    expect(querySelector).toHaveBeenCalledWith('[data-testid="login-channels"] [role="radio"][aria-checked="true"]')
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
    const props = Vue.reactive({ channels, channel: 'email' as const, sent: sentEmail, wait: null as { seconds: number } | null, pending: false, error: null as string | null })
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

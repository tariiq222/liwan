import { resolve } from 'node:path'
import * as Vue from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { DEFAULT_STUBS, loadShared } from '@liwan/ui/test/helpers/renderShared'
import { createHostNode, findNode, hostRenderer } from '@liwan/ui/test/helpers/hostRenderer'

const file = resolve(import.meta.dirname, '../PasswordForm.vue')
const passwordInput = resolve(import.meta.dirname, '../../auth/PasswordInput.vue')

// Mirrors Nuxt UI FormField's exact error-vs-help precedence so a permanently mounted `#error` slot
// would fail this test by swallowing `:help` before submission.
const UFormField = Vue.defineComponent({
  inheritAttrs: false,
  props: {
    name: { type: String, default: '' },
    help: { type: String, default: undefined },
    error: { type: [Boolean, String], default: undefined },
    ui: { type: Object, default: () => ({}) },
  },
  setup: (props, { slots, attrs }) => () => {
    const showError = props.error !== false && ((typeof props.error === 'string' && Boolean(props.error)) || Boolean(slots.error))
    return Vue.h('div', { ...attrs, 'data-field': props.name }, [
      slots.default?.(),
      showError
        ? Vue.h('div', { 'data-slot': 'error' }, slots.error ? slots.error({ error: props.error }) : String(props.error))
        : props.help
          ? Vue.h('div', { 'data-slot': 'help', class: (props.ui as { help?: string }).help }, props.help)
          : null,
    ])
  },
})

const UInput = Vue.defineComponent({
  inheritAttrs: false,
  props: { modelValue: { type: String, default: '' }, type: { type: String, default: 'text' }, disabled: Boolean, size: { type: String, default: '' } },
  emits: ['update:modelValue'],
  setup: (props, { attrs, slots, emit }) => () => Vue.h('div', { 'data-input-wrap': String(attrs['data-testid'] ?? '') }, [
    Vue.h('input', { ...attrs, type: props.type, value: props.modelValue, disabled: props.disabled, 'data-size': props.size, onInput: (event: { target: { value: string } }) => emit('update:modelValue', event.target.value) }),
    slots.leading ? Vue.h('span', { 'data-slot': 'leading' }, slots.leading()) : null,
    slots.trailing ? Vue.h('span', { 'data-slot': 'trailing' }, slots.trailing()) : null,
  ]),
})

const UButton = Vue.defineComponent({
  inheritAttrs: false,
  props: { label: { type: String, default: '' }, icon: { type: String, default: '' }, disabled: Boolean, loading: Boolean },
  setup: (props, { attrs, slots }) => () => Vue.h('button', {
    ...attrs,
    'data-icon': props.icon,
    disabled: props.disabled,
  }, slots.default?.() ?? props.label),
})

const UForm = Vue.defineComponent({
  inheritAttrs: false,
  setup: (_, { attrs, slots }) => () => Vue.h('form', attrs, slots.default?.()),
})

const messages = {
  'account.currentPassword': 'كلمة المرور الحالية',
  'account.newPassword': 'كلمة المرور الجديدة',
  'account.confirmPassword': 'تأكيد كلمة المرور الجديدة',
  'account.passwordTooShort': 'يجب أن تتكون كلمة المرور الجديدة من 12 حرفًا على الأقل.',
  'account.currentRequired': 'أدخل كلمة المرور الحالية.',
  'account.passwordMismatch': 'كلمتا المرور غير متطابقتين.',
  'account.submit': 'تغيير كلمة المرور',
  'account.success': 'تم تغيير كلمة المرور بنجاح.',
  'auth.showPassword': 'إظهار كلمة المرور',
  'auth.hidePassword': 'إخفاء كلمة المرور',
  'errors.generic': 'حدث خطأ غير متوقع.',
}

function mountForm(hydrated = true) {
  const opts = {
    messages,
    stubs: {
      ...DEFAULT_STUBS,
      UForm,
      UFormField,
      UInput,
      UButton,
      AuthPasswordInput: loadShared(passwordInput, { messages, stubs: { UInput, UButton }, globals: { useHydrated: () => Vue.ref(hydrated) } }),
      SharedFormActions: Vue.defineComponent({ setup: (_, { slots }) => () => Vue.h('div', slots.default?.()) }),
    },
    globals: {
      useHydrated: () => Vue.ref(hydrated),
      useToast: () => ({ add: vi.fn() }),
      refreshNuxtData: vi.fn(),
    },
    modules: {
      '@liwan/contracts': { PasswordChangeSchema: { parse: (v: unknown) => v } },
      '@/composables/useApi': { ApiError: class ApiError extends Error {} },
      '@/composables/passwordForm': {
        clearPasswordRefs: (fields: Record<string, { value: string }>) => {
          for (const key of Object.keys(fields)) fields[key]!.value = ''
        },
        passwordErrorField: () => null,
        validatePasswordForm: (current: string, next: string, confirm: string) => ({
          valid: Boolean(current) && next.trim().length >= 12 && next === confirm,
          weak: next.trim().length < 12,
          mismatch: next !== confirm,
        }),
      },
      '@/composables/useChangePassword': {
        useChangePassword: () => ({
          isPending: Vue.ref(false),
          mutateAsync: vi.fn(),
          reset: vi.fn(),
        }),
      },
    },
  }
  const Component = loadShared(file, opts)
  const app = hostRenderer.createApp(Component)
  for (const [name, stub] of Object.entries(opts.stubs)) app.component(name, stub)
  const host = createHostNode()
  app.mount(host)
  return host
}

describe('PasswordForm', () => {
  it('wraps the three password fields in a full-width 3-column grid and renders the password length hint visibly before submission', () => {
    const host = mountForm(true)
    const fieldsGrid = findNode(host, node => node.props['data-testid'] === 'pw-fields-grid')
    expect(fieldsGrid).toBeTruthy()
    expect(fieldsGrid?.props.class).toBe('grid gap-(--liwan-gap-card) md:grid-cols-3')
    const newField = findNode(fieldsGrid!, node => node.props['data-field'] === 'pw-new')!
    const help = findNode(newField, node => node.props['data-slot'] === 'help')
    expect(help).toBeTruthy()
    expect(help?.props.class).toContain('text-xs text-toned')
    expect(help?.text).toBe('يجب أن تتكون كلمة المرور الجديدة من 12 حرفًا على الأقل.')
    expect(findNode(newField, node => node.props['data-slot'] === 'error')).toBeUndefined()

    const submit = findNode(host, node => node.props['data-testid'] === 'pw-submit')!
    expect(submit.props.disabled).toBe(false)

    const preHydrationHost = mountForm(false)
    expect(findNode(preHydrationHost, node => node.props['data-testid'] === 'pw-submit')!.props.disabled).toBe(true)
  })

  it('toggles visibility independently for all three password fields with localized labels and aria-pressed', async () => {
    const host = mountForm(true)
    for (const [inputId, toggleId] of [
      ['pw-current', 'pw-current-toggle'],
      ['pw-new', 'pw-new-toggle'],
      ['pw-confirm', 'pw-confirm-toggle'],
    ] as const) {
      const input = () => findNode(host, node => node.props['data-testid'] === inputId)!
      const toggle = () => findNode(host, node => node.props['data-testid'] === toggleId)!

      expect(input().props.type).toBe('password')
      expect(input().props['data-size']).toBe('md')
      expect(toggle().props['data-icon']).toBe('i-lucide-eye')
      expect(toggle().props['aria-pressed']).toBe(false)
      expect(findNode(toggle(), node => node.props.class === 'sr-only')?.text).toBe('إظهار كلمة المرور')

      ;(toggle().props.onClick as () => void)()
      await Vue.nextTick()
      expect(input().props.type).toBe('text')
      expect(toggle().props['data-icon']).toBe('i-lucide-eye-off')
      expect(toggle().props['aria-pressed']).toBe(true)
      expect(findNode(toggle(), node => node.props.class === 'sr-only')?.text).toBe('إخفاء كلمة المرور')

      ;(toggle().props.onClick as () => void)()
      await Vue.nextTick()
      expect(input().props.type).toBe('password')
      expect(toggle().props['data-icon']).toBe('i-lucide-eye')
      expect(toggle().props['aria-pressed']).toBe(false)
    }
  })

  it('hides a revealed password again once a successful change clears the form', async () => {
    const host = mountForm(true)
    const input = (id: string) => findNode(host, node => node.props['data-testid'] === id)!
    const toggle = (id: string) => findNode(host, node => node.props['data-testid'] === `${id}-toggle`)!
    for (const [id, value] of [['pw-current', 'old-password'], ['pw-new', 'a-much-longer-password'], ['pw-confirm', 'a-much-longer-password']] as const) {
      ;(input(id).props.onInput as (event: { target: { value: string } }) => void)({ target: { value } })
    }
    ;(toggle('pw-new').props.onClick as () => void)()
    await Vue.nextTick()
    expect(input('pw-new').props.type).toBe('text')

    const form = findNode(host, node => node.props.novalidate !== undefined)!
    await (form.props.onSubmit as () => Promise<void>)()
    await Vue.nextTick()

    expect(input('pw-new').props.type).toBe('password')
    expect(toggle('pw-new').props['data-icon']).toBe('i-lucide-eye')
    expect(input('pw-new').props.value).toBe('')
  })
})

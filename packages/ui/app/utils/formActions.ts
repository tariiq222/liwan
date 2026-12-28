import type { InjectionKey, Ref } from 'vue'

/** The action modal owns the footer surface; forms own their actions and submission. */
export const FORM_ACTIONS_HOST: InjectionKey<{
  target: Ref<HTMLElement | null>
  active: Ref<number>
}> = Symbol('liwan-form-actions')

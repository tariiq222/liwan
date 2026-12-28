import { createVNode, type ComponentInternalInstance } from 'vue'
import { describe, expect, it } from 'vitest'
import { createTaskControlKeys } from '../taskControlKeys'

const control = (key: string, component = {} as ComponentInternalInstance) => Object.assign(createVNode('button', { key }), { component })

describe('task control locale keys', () => {
  it('replaces idle SSR controls but preserves a mounted mutation observer across locale changes', () => {
    const keys = createTaskControlKeys()
    const arabic = keys.key('state', 101, 'ar')
    expect(keys.key('state', 101, 'en')).not.toBe(arabic)
    keys.mounted('state', 101, control(arabic))
    expect(keys.key('state', 101, 'en')).toBe(arabic)
    expect(keys.key('priority', 101, 'en')).not.toBe(keys.key('priority', 101, 'ar'))
    expect(keys.key('mobile-state', 101, 'en')).not.toBe(keys.key('mobile-state', 101, 'ar'))
    expect(keys.key('state', 102, 'en')).not.toBe(keys.key('state', 102, 'ar'))
  })

  it('releases unmounted controls without letting an old instance erase its replacement', () => {
    const keys = createTaskControlKeys()
    const old = control(keys.key('state', 101, 'ar'))
    keys.mounted('state', 101, old)
    keys.unmounted('state', 101, old)
    const replacement = control(keys.key('state', 101, 'en'))
    keys.mounted('state', 101, replacement)
    keys.unmounted('state', 101, old)
    expect(keys.key('state', 101, 'ar')).toBe(replacement.key)
    const sameLocaleReplacement = control(replacement.key as string)
    keys.mounted('state', 101, sameLocaleReplacement)
    keys.unmounted('state', 101, replacement)
    expect(keys.key('state', 101, 'ar')).toBe(sameLocaleReplacement.key)
    keys.unmounted('state', 101, control(sameLocaleReplacement.key as string, sameLocaleReplacement.component!))
    expect(keys.key('state', 101, 'ar')).toBe(old.key)
  })

  it('keeps table lifetimes isolated', () => {
    const first = createTaskControlKeys()
    const second = createTaskControlKeys()
    first.mounted('state', 101, control(first.key('state', 101, 'ar')))
    expect(first.key('state', 101, 'en')).not.toBe(second.key('state', 101, 'en'))
  })
})

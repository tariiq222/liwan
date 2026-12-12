import { ref, nextTick } from 'vue'
import { describe, expect, it, vi } from 'vitest'
import { ApiError } from '../../useApi'
import { useIvrWorkspace } from '../useIvrWorkspace'
import type { TelephonyIvr } from '@liwan/contracts'
const empty = () => ({ menus: [], bindings: [], closedPromptId: null })
function setup() {
  vi.stubGlobal('useI18n', () => ({ t: (key: string) => key }))
  const source = ref<TelephonyIvr>({ revision: 3, draft: empty(), active: empty(), pending: false })
  const writable = ref(true)
  const persist = vi.fn(async (body) => ({ ...source.value, revision: 4, draft: body.draft }))
  const publish = vi.fn(async () => ({ ...source.value, active: source.value.draft, pending: false }))
  const workspace = useIvrWorkspace({ source: () => source.value, writable, persist, publish, adopt: value => { source.value = value }, reload: async () => source.value })
  return { source, writable, persist, publish, ...workspace }
}
describe('IVR workspace save and activation safety', () => {
  it('keeps invalid submenu graphs away from persistence and activation', async () => {
    const screen = setup()
    screen.draft.value.menus = [{ key: 'main', name: 'Main', promptId: 4, timeoutSeconds: 5, attempts: 2, options: [{ digit: '1', destination: { type: 'menu', menuKey: 'main' } }], fallback: { type: 'hangup' } }]
    expect(screen.valid.value).toBe(false)
    await screen.save(); await screen.activate()
    expect(screen.persist).not.toHaveBeenCalled()
    expect(screen.publish).not.toHaveBeenCalled()
    expect(screen.state.value.message).toBe('telephony.ivr.graphError.cycle')
  })
  it('saves the draft with the loaded revision and publishes only the saved configuration', async () => {
    const screen = setup()
    screen.draft.value.closedPromptId = 7
    await screen.activate()
    expect(screen.publish).not.toHaveBeenCalled()
    await screen.save()
    expect(screen.persist).toHaveBeenCalledWith({ revision: 3, draft: { ...empty(), closedPromptId: 7 } })
    expect(screen.state.value.dirty).toBe(false)
    await screen.activate()
    expect(screen.publish).toHaveBeenCalledWith({ revision: 4 })
    expect(screen.source.value.active.closedPromptId).toBe(7)
  })
  it('retains the last active state and editable saved draft after sync failure, allowing retry', async () => {
    const screen = setup()
    screen.source.value = { ...screen.source.value, draft: { ...empty(), closedPromptId: 7 } }
    await nextTick()
    screen.publish.mockRejectedValueOnce(new ApiError(503, 'unavailable', 'Offline'))
    await screen.activate()
    expect(screen.source.value.active).toEqual(empty())
    expect(screen.activationError.value).toBe('Offline')
    await screen.activate()
    expect(screen.source.value.active.closedPromptId).toBe(7)
  })
  it('locks a stale draft and retains local changes until reload', async () => {
    const screen = setup()
    screen.draft.value.closedPromptId = 7
    screen.persist.mockRejectedValueOnce(new ApiError(409, 'conflict', 'Stale'))
    await screen.save()
    expect(screen.state.value.conflict).toBe(true)
    expect(screen.draft.value.closedPromptId).toBe(7)
    await screen.activate()
    expect(screen.publish).not.toHaveBeenCalled()
    await screen.reload()
    expect(screen.draft.value.closedPromptId).toBeNull()
    expect(screen.state.value.conflict).toBe(false)
  })
  it('blocks edits and activation without authorization or before hydration', async () => {
    const screen = setup()
    screen.writable.value = false
    screen.draft.value.closedPromptId = 7
    await screen.save(); await screen.activate()
    expect(screen.persist).not.toHaveBeenCalled()
    expect(screen.publish).not.toHaveBeenCalled()
  })
})

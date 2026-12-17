import { describe, expect, it, vi } from 'vitest'
import { revealSettingsCard, settingsPartId } from '../settingsReveal'

/** A card element with its ancestor anchors, outermost last, and whether it is laid out. */
function element(id: string, visible: boolean, parent: unknown = null) {
  const el: Record<string, unknown> = {
    id,
    getClientRects: () => (visible ? [{}] : []),
    parentElement: parent,
    closest: () => {
      for (let node = el.parentElement as Record<string, unknown> | null; node; node = node.parentElement as Record<string, unknown> | null) if (node.anchor) return node
      return null
    },
  }
  return el
}
const anchored = (id: string, visible: boolean, parent: unknown = null) => Object.assign(element(id, visible, parent), { anchor: true })

describe('settingsPartId', () => {
  it('names the outermost anchor around a card, and the card itself when it has none', () => {
    const part = anchored('leave', false)
    const card = anchored('leave-policy', false, part)
    expect(settingsPartId(card as never)).toBe('leave')
    expect(settingsPartId(part as never)).toBe('leave')
  })
})

describe('revealSettingsCard', () => {
  it('opens the part that holds a hidden card, not the card id', async () => {
    const part = anchored('payroll', false)
    const card = anchored('payroll-general', false, part)
    const open = vi.fn(async () => undefined)
    await revealSettingsCard('payroll-general', { doc: { getElementById: () => card as never }, open })
    expect(open).toHaveBeenCalledWith('#payroll')
  })

  it('does nothing for a visible card or an unknown id', async () => {
    const open = vi.fn(async () => undefined)
    await revealSettingsCard('a', { doc: { getElementById: () => anchored('a', true) as never }, open })
    await revealSettingsCard('b', { doc: { getElementById: () => null }, open })
    expect(open).not.toHaveBeenCalled()
  })
})

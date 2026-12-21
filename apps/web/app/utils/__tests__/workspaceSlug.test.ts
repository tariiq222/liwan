import { describe, expect, it } from 'vitest'
import { workspaceSlugShapeOk } from '../workspaceSlug'

describe('workspace slug on the client', () => {
  it('accepts the shapes the contract accepts and refuses the rest', () => {
    for (const ok of ['acme', 'acme-2', 'a1b']) expect(workspaceSlugShapeOk(ok)).toBe(true)
    for (const bad of ['ab', 'a'.repeat(31), '-acme', 'acme-', 'a--b', '1234', 'Acme', 'acme co']) expect(workspaceSlugShapeOk(bad)).toBe(false)
  })
})

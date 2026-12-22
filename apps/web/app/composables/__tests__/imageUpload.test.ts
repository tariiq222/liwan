import { describe, expect, it } from 'vitest'
import { IMAGE_UPLOAD_LIMITS } from '@liwan/contracts'
import { imageProblem } from '../imageUpload'

describe('imageProblem', () => {
  it('accepts a JPEG or PNG within the size limit', () => {
    expect(imageProblem({ type: 'image/jpeg', size: 1 })).toBeNull()
    expect(imageProblem({ type: 'image/png', size: IMAGE_UPLOAD_LIMITS.bytes })).toBeNull()
  })

  it('refuses another type, an empty file and a file over the limit', () => {
    expect(imageProblem({ type: 'image/gif', size: 10 })).toBe('type')
    expect(imageProblem({ type: 'application/pdf', size: 10 })).toBe('type')
    expect(imageProblem({ type: 'image/png', size: 0 })).toBe('empty')
    expect(imageProblem({ type: 'image/png', size: IMAGE_UPLOAD_LIMITS.bytes + 1 })).toBe('tooLarge')
  })
})

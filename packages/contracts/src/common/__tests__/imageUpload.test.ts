import { describe, expect, it } from 'vitest'
import { IMAGE_UPLOAD_LIMITS, ImageUploadSchema } from '../imageUpload'

const IMAGE = { name: 'p.png', mimetype: 'image/png', data: 'iVBORw0KGgo=' }

describe('ImageUploadSchema', () => {
  it('matches the 5 MB limit of liwan_api/serializers/image.py in base64 characters', () => {
    expect(IMAGE_UPLOAD_LIMITS.data).toBe(4 * Math.floor((5 * 1024 * 1024 + 2) / 3))
  })

  it('takes a named JPEG or PNG with base64 data and nothing else', () => {
    expect(ImageUploadSchema.parse(IMAGE)).toEqual(IMAGE)
    expect(ImageUploadSchema.parse({ ...IMAGE, name: ' p.png ', mimetype: 'image/jpeg' }).name).toBe('p.png')
    expect(() => ImageUploadSchema.parse({ ...IMAGE, mimetype: 'image/gif' })).toThrow()
    expect(() => ImageUploadSchema.parse({ ...IMAGE, name: '  ' })).toThrow()
    expect(() => ImageUploadSchema.parse({ ...IMAGE, name: 'x'.repeat(IMAGE_UPLOAD_LIMITS.name + 1) })).toThrow()
    expect(() => ImageUploadSchema.parse({ ...IMAGE, name: 'a\0b.png' })).toThrow()
    expect(() => ImageUploadSchema.parse({ ...IMAGE, data: '' })).toThrow()
    expect(() => ImageUploadSchema.parse({ ...IMAGE, data: 'A'.repeat(IMAGE_UPLOAD_LIMITS.data + 1) })).toThrow()
    expect(() => ImageUploadSchema.parse({ ...IMAGE, extra: 1 })).toThrow()
  })
})

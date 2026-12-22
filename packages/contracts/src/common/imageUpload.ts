import { z } from 'zod'

// The one image upload on the wire, parsed by odoo-addons/liwan_api/serializers/image.py: a product's image and a
// customer's logo. `data` is base64 text: four characters encode three bytes, so 5 MB of file is at most `data`
// characters (MAX_ENCODED_CHARS there).
export const IMAGE_UPLOAD_LIMITS = { name: 255, bytes: 5 * 1024 * 1024, data: 4 * Math.ceil((5 * 1024 * 1024) / 3) } as const

/** The image formats an upload may be; the file must really be the type it says. */
export const ImageUploadMimetypeSchema = z.enum(['image/jpeg', 'image/png'])

/** An uploaded image: a JPEG or PNG of at most 5 MB, base64 in `data`. */
export const ImageUploadSchema = z.object({
  name: z.string().trim().min(1).max(IMAGE_UPLOAD_LIMITS.name).refine(name => !name.includes('\0'), 'no NUL character in the name'),
  mimetype: ImageUploadMimetypeSchema,
  data: z.string().min(1).max(IMAGE_UPLOAD_LIMITS.data),
}).strict()

export type ImageUploadMimetype = z.infer<typeof ImageUploadMimetypeSchema>
export type ImageUpload = z.infer<typeof ImageUploadSchema>

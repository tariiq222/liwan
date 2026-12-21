import { IMAGE_UPLOAD_LIMITS, ImageUploadMimetypeSchema, type ImageUpload } from '@liwan/contracts'
import { fileToBase64 } from '../utils/attachmentFile'

// The image rules shared by every record that takes a picture (a product's image, a customer's logo): a JPEG or PNG of at
// most 5 MB, sent as `{name, mimetype, data}`. `ImageUploadSchema` in the contracts is the one definition.

/** What the user did with the file: nothing, took a new one, or removed the stored one. */
export type ImageChange = { kind: 'keep' } | { kind: 'remove' } | { kind: 'set'; image: ImageUpload }

export const IMAGE_ACCEPT = 'image/jpeg,image/png'

export type ImageProblem = 'type' | 'empty' | 'tooLarge'

/** What the contract allows of a chosen file, checked before it is read: a JPEG or PNG, not empty, at most the limit. */
export function imageProblem(file: Pick<File, 'type' | 'size'>): ImageProblem | null {
  if (!ImageUploadMimetypeSchema.safeParse(file.type).success) return 'type'
  if (file.size <= 0) return 'empty'
  return file.size > IMAGE_UPLOAD_LIMITS.bytes ? 'tooLarge' : null
}

/** The `{name, mimetype, data}` body of a file that passed `imageProblem`; `data` is base64 text. */
export async function imageBody(file: File): Promise<ImageUpload> {
  return { name: file.name.slice(0, IMAGE_UPLOAD_LIMITS.name), mimetype: ImageUploadMimetypeSchema.parse(file.type), data: await fileToBase64(file) }
}

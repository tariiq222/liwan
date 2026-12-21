import type { InboxChannelKind } from '@liwan/contracts'
import { formatFileSize } from '../../utils/fileSize'

// What an agent may attach to a reply, checked in the composer before the upload so a refusal is immediate.
// The limits are the channel's: WhatsApp takes Meta's media rules narrowed by the platform, and TikTok takes one
// JPEG/PNG of up to 3 MB without a caption (D3). The file travels as base64 JSON, like every LiwanOS attachment;
// the server answers 413 `payload_too_large` above the same sizes, which is what the composer prevents.

const MIB = 1024 * 1024
export const INBOX_IMAGE_MAX_BYTES = 5 * MIB
export const INBOX_FILE_MAX_BYTES = 10 * MIB
export const INBOX_TIKTOK_IMAGE_MAX_BYTES = 3 * MIB

const IMAGE_TYPES = ['image/jpeg', 'image/png']
const VIDEO_TYPES = ['video/mp4', 'video/3gpp']
const AUDIO_TYPES = ['audio/aac', 'audio/amr', 'audio/mpeg', 'audio/mp4', 'audio/ogg']
const TWILIO_DOCUMENT_TYPES = {
  '.pdf': 'application/pdf',
  '.doc': 'application/msword',
  '.docx': 'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
  '.xls': 'application/vnd.ms-excel',
  '.xlsx': 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
  '.ppt': 'application/vnd.ms-powerpoint',
  '.pptx': 'application/vnd.openxmlformats-officedocument.presentationml.presentation',
}
const WHATSAPP_MEDIA_TYPES = [...IMAGE_TYPES, ...VIDEO_TYPES, ...AUDIO_TYPES]
const TWILIO_MEDIA_TYPES = [...WHATSAPP_MEDIA_TYPES, ...Object.values(TWILIO_DOCUMENT_TYPES)]
const TWILIO_UPLOAD_ACCEPT = [...TWILIO_MEDIA_TYPES, ...Object.keys(TWILIO_DOCUMENT_TYPES)].join(',')

/** The `accept` list of the file picker: the media WhatsApp takes plus common documents. */
export const INBOX_UPLOAD_ACCEPT = [
  ...WHATSAPP_MEDIA_TYPES, ...Object.keys(TWILIO_DOCUMENT_TYPES), '.txt',
].join(',')

/** TikTok takes one image, JPEG or PNG, and nothing else. */
export const INBOX_TIKTOK_UPLOAD_ACCEPT = IMAGE_TYPES.join(',')

export function inboxUploadAccept(kind: InboxChannelKind, twilio = false): string {
  if (kind === 'tiktok') return INBOX_TIKTOK_UPLOAD_ACCEPT
  return twilio ? TWILIO_UPLOAD_ACCEPT : INBOX_UPLOAD_ACCEPT
}

export type InboxUploadProblem = { reason: 'empty' | 'unsupported' } | { reason: 'tooLarge'; limitMb: number }

/** Why a file cannot be sent, or null when it can. Image, video and audio types outside WhatsApp's list are refused; any other type is a document there. */
export function inboxUploadProblem(file: { type: string; size: number }, kind: InboxChannelKind = 'whatsapp', twilio = false): InboxUploadProblem | null {
  if (file.size <= 0) return { reason: 'empty' }
  if (kind === 'tiktok') {
    if (!IMAGE_TYPES.includes(file.type)) return { reason: 'unsupported' }
    return file.size > INBOX_TIKTOK_IMAGE_MAX_BYTES ? { reason: 'tooLarge', limitMb: INBOX_TIKTOK_IMAGE_MAX_BYTES / MIB } : null
  }
  if (twilio && !TWILIO_MEDIA_TYPES.includes(file.type)) return { reason: 'unsupported' }
  const family = file.type.split('/')[0]
  const media = family === 'image' ? IMAGE_TYPES : family === 'video' ? VIDEO_TYPES : family === 'audio' ? AUDIO_TYPES : undefined
  if (media && !media.includes(file.type)) return { reason: 'unsupported' }
  const limit = family === 'image' ? INBOX_IMAGE_MAX_BYTES : INBOX_FILE_MAX_BYTES
  return file.size > limit ? { reason: 'tooLarge', limitMb: limit / MIB } : null
}

/** The longest caption WhatsApp takes on a file; the text reply itself may be longer. */
export const INBOX_CAPTION_MAX = 1024

/** Twilio accepts captions on WhatsApp images. Meta also allows captions on video and documents. */
export function inboxAcceptsCaption(mimetype: string, kind: InboxChannelKind = 'whatsapp', twilio = false): boolean {
  if (kind !== 'whatsapp') return false
  return twilio ? IMAGE_TYPES.includes(mimetype) : !mimetype.startsWith('audio/')
}

/** The size a file row shows, in the interface language (the shared formatter, not a hardcoded English unit). */
export function inboxFileSize(bytes: number, t: (key: string, params?: Record<string, unknown>) => string): string {
  return formatFileSize(bytes, t)
}

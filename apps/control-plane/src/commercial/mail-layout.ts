import { isAllowedInvitationOrigin } from './invitation-tokens.js'
import type { MailAdapter, MailMessage } from './mail-adapter.js'

/**
 * The one layout of every email the control plane sends (owner-approved mockup, 2026-12-03): one section, each line in Arabic
 * (right to left) with its English translation directly beneath it in a smaller, lighter line. A sender describes a message as
 * structured blocks of plain text; this module is the only place that produces HTML, and it escapes every value, so tenant or
 * user text never reaches the markup raw. The HTML is tables and inline styles only (no script, no SVG), with a plain-text
 * part that carries the same content.
 */

/** A line in both languages; a line with no English (an operator alert carrying free text) shows the Arabic alone. */
export type Bilingual = { ar: string; en?: string }

export type MailBlock =
  | ({ type: 'p' } & Bilingual)
  | ({ type: 'note' } & Bilingual)
  | { type: 'button'; ar: string; en: string; url: string }
  /** The one-time code: a box that selects whole on one touch, with the copy hint under it. */
  | { type: 'code'; code: string }
  /** A workspace: the company name (Arabic) and its address; `null` name shows the address alone. */
  | { type: 'workspace'; name: string | null; url: string }
  /** Label and value rows (an invoice, a request): the label in both languages, the value as given. */
  | { type: 'facts'; rows: { ar: string; en?: string; value: string }[] }

export type MailContent = {
  title: Bilingual
  /** The small pill above the title, e.g. "Workspaces". */
  tag?: Bilingual
  /** Replaces the subject built from the title (an operator alert's subject carries its need tag). */
  subject?: string
  /** Put at the start of the subject: the sign-in or confirmation code, so it shows in the notification. */
  subjectPrefix?: string
  blocks: MailBlock[]
}

/** Where the two hosted images live: the public origin of this deployment, never taken from a request or a customer. */
export type MailAssets = { origin: string }

const INK = '#14102a'
const MARK_PATH = '/email/mark.png'
const TILE_PATH = '/email/sadu-tile.png'

export const MAIL_FOOTER = {
  ar: 'هذه رسالة آلية من نظام ليوان، ولا يتم الرد على هذا البريد.',
  en: 'This is an automated message from LiwanOS. Replies to this address are not read.',
  rights: '© نظام ليوان · LiwanOS',
} as const
export const CODE_HINT = { ar: 'المس الرمز مرة واحدة لتحديده كاملًا ثم انسخه', en: 'Tap the code once to select it all, then copy' } as const
export const COPY_CHIP = { ar: 'نسخ الرمز', en: 'Copy code' } as const

/** The image origin from the environment: the public origin in shared mode, the first fixed return origin otherwise; none when unset or unusable. */
export function mailAssetsFromEnv(env: Record<string, string | undefined>): MailAssets | undefined {
  const entries = (env.LIWAN_PAYMENT_RETURN_ORIGINS ?? '').split(',').map(s => s.trim()).filter(Boolean)
  const candidate = env.LIWAN_TENANCY_MODE === 'shared' ? env.LIWAN_PAYMENT_PROSPECT_ORIGIN : entries.find(e => !e.includes('*'))
  if (!candidate || !isAllowedInvitationOrigin(candidate)) return undefined
  return { origin: new URL(candidate).origin }
}

export function escapeHtml(value: string): string {
  return value.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;').replace(/'/g, '&#39;')
}

/** The same text as one escaped HTML string; a line break in the text stays a line break. */
const html = (value: string) => escapeHtml(value).replace(/\r?\n/g, '<br>')
/** Control characters (and so header injection) never reach a subject or a link label. */
const oneLine = (value: string) => value.replace(/[\u0000-\u001f\u007f-\u009f\u2028\u2029]+/g, ' ').replace(/\s+/g, ' ').trim()

/** The first label of an address's host, which names a workspace in English: `https://webvue.liwanos.com/x` -> `webvue`. */
export function workspaceLabel(url: string): string {
  try { return new URL(url).hostname.split('.')[0] ?? '' } catch { return '' }
}

/** How the English line names a workspace: the first label of its own tenant host (`webvue`); anywhere else (a shared or public address) the company name. */
export function englishWorkspaceName(name: string, origin: string | null, tenantHost: boolean): string {
  return (tenantHost && origin && workspaceLabel(origin)) || name
}

function safeUrl(url: string): string {
  let parsed: URL
  try { parsed = new URL(url) } catch { throw new Error('mail_link_invalid') }
  if (parsed.protocol !== 'https:' && parsed.protocol !== 'http:') throw new Error('mail_link_invalid')
  return parsed.href
}

const ROW = 'padding:0 40px'
function arLine(text: string, size: number, color: string, weight = 400): string {
  return `<tr><td dir="rtl" style="${ROW};text-align:right;font-size:${size}px;font-weight:${weight};line-height:1.75;color:${color}">${html(text)}</td></tr>`
}
function enLine(text: string, size: number, color: string, after: number): string {
  return `<tr><td dir="ltr" style="padding:2px 40px ${after}px;text-align:left;font-size:${size}px;line-height:1.6;color:${color}">${html(text)}</td></tr>`
}
function pair(line: Bilingual, ar: [number, string, number?], en: [number, string, number]): string {
  return arLine(line.ar, ar[0], ar[1], ar[2]) + (line.en === undefined ? '' : enLine(line.en, en[0], en[1], en[2]))
}

function blockHtml(block: MailBlock): string {
  switch (block.type) {
    case 'p': return pair(block, [15, '#2a2547'], [12, '#8b88a0', 10])
    case 'note': return pair(block, [13, '#6b6880'], [12, '#8b88a0', 0])
    case 'button': return `<tr><td align="center" style="padding:14px 40px 10px"><a href="${escapeHtml(safeUrl(block.url))}" style="display:inline-block;background:${INK};color:#fff;text-decoration:none;border-radius:12px;padding:14px 34px;text-align:center"><span style="display:block;font-size:16px;font-weight:700">${html(block.ar)}</span><span style="display:block;font-size:12px;color:#c9c5dd;margin-top:2px">${html(block.en)}</span></a></td></tr>`
    case 'code': return `<tr><td style="padding:10px 40px 14px"><div style="direction:ltr;text-align:center;font-size:38px;font-weight:700;letter-spacing:12px;background:#faf9fc;border:1px dashed #cfcbe0;border-radius:14px;padding:22px 0;color:${INK};font-family:Menlo,Consolas,monospace;-webkit-user-select:all;user-select:all">${html(block.code)}</div><div style="text-align:center;margin-top:12px"><span style="display:inline-block;border:1px solid #cfcbe0;border-radius:10px;padding:8px 18px;font-size:13px;font-weight:600;color:${INK};-webkit-user-select:all;user-select:all">&#x2398; ${COPY_CHIP.ar} · <span dir="ltr">${COPY_CHIP.en}</span></span></div><div dir="rtl" style="text-align:center;font-size:12px;color:#8b88a0;margin-top:6px">${CODE_HINT.ar} · <span dir="ltr">${CODE_HINT.en}</span></div></td></tr>`
    case 'workspace': {
      const href = escapeHtml(safeUrl(block.url))
      const host = escapeHtml(new URL(safeUrl(block.url)).host)
      const name = block.name ? `<span style="font-size:16px;font-weight:700;color:${INK}">${html(oneLine(block.name))}</span><br>` : ''
      return `<tr><td style="padding:10px 40px 14px"><table role="presentation" width="100%" style="border:1px solid #e8e6f0;border-radius:14px;background:#faf9fc"><tr><td dir="rtl" style="padding:16px 18px;text-align:right">${name}<a href="${href}" dir="ltr" style="font-size:13px;color:#6b6880;text-decoration:none">${host}</a></td><td style="padding:16px 18px;text-align:left" width="1"><a href="${href}" style="font-size:13px;font-weight:700;color:${INK};white-space:nowrap">فتح ← <span dir="ltr">Open</span></a></td></tr></table></td></tr>`
    }
    case 'facts': {
      const rows = block.rows.map(row => `<tr><td dir="rtl" style="padding:8px 18px;text-align:right;font-size:13px;color:#2a2547">${html(row.ar)}${row.en === undefined ? '' : `<br><span dir="ltr" style="font-size:11px;color:#8b88a0">${html(row.en)}</span>`}</td><td dir="auto" style="padding:8px 18px;text-align:left;font-size:14px;font-weight:700;color:${INK}">${html(oneLine(row.value))}</td></tr>`).join('')
      return `<tr><td style="padding:10px 40px 14px"><table role="presentation" width="100%" style="border:1px solid #e8e6f0;border-radius:14px;background:#faf9fc">${rows}</table></td></tr>`
    }
  }
}

function blockText(block: MailBlock): string[] {
  switch (block.type) {
    case 'p': case 'note': return [block.ar, ...(block.en === undefined ? [] : [block.en])]
    case 'button': return [`${block.ar} / ${block.en}`, safeUrl(block.url)]
    case 'code': return [`${block.code}`, `${CODE_HINT.ar} · ${CODE_HINT.en}`]
    case 'workspace': return [...(block.name ? [oneLine(block.name)] : []), safeUrl(block.url)]
    case 'facts': return block.rows.map(row => `${row.ar}${row.en === undefined ? '' : ` / ${row.en}`}: ${oneLine(row.value)}`)
  }
}

export function mailSubject(content: MailContent): string {
  const base = content.subject ?? (content.title.en === undefined ? content.title.ar : `${content.title.ar} | ${content.title.en}`)
  return oneLine(content.subjectPrefix ? `${content.subjectPrefix} | ${base}` : base)
}

export function renderMailText(content: MailContent): string {
  const sections = [
    [oneLine(content.title.ar), ...(content.title.en === undefined ? [] : [oneLine(content.title.en)])],
    ...content.blocks.map(blockText),
    [MAIL_FOOTER.ar, MAIL_FOOTER.en, MAIL_FOOTER.rights],
  ]
  return sections.map(lines => lines.join('\n')).join('\n\n') + '\n'
}

export function renderMailHtml(content: MailContent, assets?: MailAssets): string {
  const tile = assets ? `${assets.origin}${TILE_PATH}` : ''
  const mark = assets ? `<img src="${escapeHtml(assets.origin + MARK_PATH)}" width="34" height="34" alt="" style="vertical-align:middle;border:0;display:inline-block"> ` : ''
  const outerBackground = tile ? ` background="${escapeHtml(tile)}"` : ''
  const outerStyle = `background:${INK}${tile ? ` url(${escapeHtml(tile)}) repeat` : ''};background-size:230px;padding:48px 12px`
  const tag = content.tag ? `<tr><td style="padding:36px 40px 6px" dir="rtl"><span style="display:inline-block;background:#f2f1f6;color:${INK};font-size:12px;font-weight:600;border-radius:8px;padding:5px 12px">${html(content.tag.ar)}${content.tag.en === undefined ? '' : ` · <span dir="ltr">${html(content.tag.en)}</span>`}</span></td></tr>` : '<tr><td style="height:30px"></td></tr>'
  return `<!DOCTYPE html><html lang="ar" dir="rtl"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta name="color-scheme" content="light"><title>${html(oneLine(content.title.ar))}</title></head>`
    + `<body style="margin:0;font-family:Tahoma,Arial,'IBM Plex Sans Arabic',sans-serif;background:${INK}">`
    + `<table role="presentation" width="100%" cellpadding="0" cellspacing="0" bgcolor="${INK}"${outerBackground} style="${outerStyle}"><tr><td align="center">`
    + `<table role="presentation" width="600" cellpadding="0" cellspacing="0" bgcolor="#ffffff" style="max-width:600px;width:100%;background:#fff;border-radius:18px;overflow:hidden;border:1px solid #e8e6f0">`
    + `<tr><td bgcolor="${INK}" style="background:${INK};padding:28px 40px 24px" dir="rtl"><table role="presentation" width="100%"><tr>`
    + `<td style="color:#fff;font-size:20px;font-weight:700;white-space:nowrap">${mark}<span style="vertical-align:middle;margin-right:10px">نظام ليوان</span></td>`
    + `<td align="left" style="color:#8f8aad;font-size:12px;letter-spacing:1px;direction:ltr">LiwanOS</td></tr></table></td></tr>`
    + `<tr><td style="height:8px;background:repeating-linear-gradient(90deg,${INK} 0 10px,#2d2650 10px 14px,${INK} 14px 24px,#4a4278 24px 28px)"></td></tr>`
    + tag
    + arLine(oneLine(content.title.ar), 24, INK, 700)
    + (content.title.en === undefined ? '<tr><td style="height:16px"></td></tr>' : enLine(oneLine(content.title.en), 21, '#8b88a0', 16))
    + content.blocks.map(blockHtml).join('')
    + `<tr><td style="padding:26px 40px 0"><div style="border-top:1px solid #e8e6f0"></div></td></tr>`
    + `<tr><td style="padding:18px 40px 30px;text-align:center;font-size:12px;line-height:1.8;color:#9a97ad"><span style="font-size:13px;color:#6b6880">${MAIL_FOOTER.ar}</span><br><span dir="ltr" style="color:#9a97ad">${MAIL_FOOTER.en}</span><br><span style="display:inline-block;margin-top:10px;color:#9a97ad">© نظام ليوان · <span dir="ltr">LiwanOS</span></span></td></tr>`
    + `</table></td></tr></table></body></html>`
}

/** The subject, plain text and HTML of a message; `assets` is the adapter's, none when it has no public origin to build image links from. */
export function renderMail(content: MailContent, assets?: MailAssets): Required<Pick<MailMessage, 'subject' | 'text' | 'html'>> {
  return { subject: mailSubject(content), text: renderMailText(content), html: renderMailHtml(content, assets) }
}

/** Sends one rendered message through an adapter, with the images of that adapter's deployment. */
export function sendMail(mail: MailAdapter, input: { to: string; message_id: string; content: MailContent }) {
  return mail.send({ to: input.to, message_id: input.message_id, ...renderMail(input.content, mail.assets) })
}

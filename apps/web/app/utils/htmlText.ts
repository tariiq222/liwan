/** Read stored HTML as the plain text a textarea or a one-line preview shows. */
export function plainTextFromHtml(value: string | null | undefined) {
  if (!value) return ''
  return value
    .replace(/<br\s*\/?>(\n)?/gi, '\n')
    .replace(/<\/p\s*>/gi, '\n')
    .replace(/<[^>]*>/g, '')
    .replace(/&nbsp;/gi, ' ')
    .replace(/&lt;/gi, '<')
    .replace(/&gt;/gi, '>')
    .replace(/&quot;/gi, '"')
    .replace(/&#39;/g, "'")
    // Last, so an escaped entity such as `&amp;lt;` stays the text `&lt;`.
    .replace(/&amp;/gi, '&')
    .replace(/\n{3,}/g, '\n\n')
    .trim()
}

/** Encode plain textarea text as safe HTML while retaining user line breaks. */
export function plainTextToHtml(value: string): string {
  const escaped = value.replace(/[&<>"']/g, character => ({
    '&': '&amp;',
    '<': '&lt;',
    '>': '&gt;',
    '"': '&quot;',
    "'": '&#39;',
  })[character] ?? character)
  return escaped.replace(/\r\n|\r|\n/g, '<br>')
}

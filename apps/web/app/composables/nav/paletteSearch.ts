// Relative import: this module is unit-tested directly under plain vitest.
import { foldForIndex } from '../../utils/searchFold'

/**
 * The palette's Fuse wiring, kept out of the component so the fold can be tested without mounting it.
 *
 * Fuse scores on the raw string, so folding only the index makes the search fail on the correct spelling: the stored
 * «مهمة» becomes «مهمه» while the typed «مهمة» stays as it was, and the two no longer match. Both sides therefore go
 * through {@link foldForIndex}: every field Fuse indexes, and the term the user types.
 */

/** The text Fuse indexes for one field: a non-string field indexes as empty rather than as `undefined`. */
export function paletteIndexText(item: Record<string, unknown>, path: string | string[]): string {
  const field = Array.isArray(path) ? path[0] : path
  const value = field === undefined ? undefined : item[field]
  return typeof value === 'string' ? foldForIndex(value) : ''
}

/** The term the palette searches with, folded exactly like the index it is matched against. */
export function paletteSearchTerm(term: string): string {
  return foldForIndex(term)
}

const SEARCH_FIELDS = ['label', 'description', 'suffix'] as const

/**
 * Filters palette items against the user's raw input using Arabic-aware folding without ever mutating
 * the visible `<input>` text. Every whitespace-separated token must match at least one indexed field;
 * prefix matches on `label` rank ahead of mid-string matches while preserving order within each tier.
 */
export function filterPaletteItems<T extends Record<string, unknown>>(rawTerm: string, items: readonly T[]): T[] {
  const foldedQuery = paletteSearchTerm(rawTerm).trim()
  if (!foldedQuery) return [...items]
  const tokens = foldedQuery.split(/\s+/).filter(Boolean)
  const prefixMatches: T[] = []
  const otherMatches: T[] = []
  for (const item of items) {
    const label = paletteIndexText(item, 'label')
    const haystack = SEARCH_FIELDS.map(field => paletteIndexText(item, field)).filter(Boolean).join(' ')
    if (!tokens.every(token => haystack.includes(token))) continue
    if (label.startsWith(foldedQuery)) prefixMatches.push(item)
    else otherMatches.push(item)
  }
  return [...prefixMatches, ...otherMatches]
}

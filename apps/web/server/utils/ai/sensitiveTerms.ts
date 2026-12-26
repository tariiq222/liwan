/**
 * The outbound data policy's sentence scan (spec 2026-11-04 §6.12, layer 2): every sentence that carries a sensitive term is
 * withheld whole, for good. It ports `odoo-addons/liwan_platform/outbound_terms.py`, which says how a term is found, and reads
 * the same term list. Keep the two in step: `odoo-addons/liwan_platform/tests/outbound_term_cases.json` holds the cases both
 * are tested against. Error reports never run it: they share the value scan (`shared/utils/sensitiveValues.ts`) only.
 */
import listed from '../../../../../odoo-addons/liwan_platform/data/sensitive_terms.json'
import { replaceSpans, SENTENCE_WITHHELD, type Span } from '../../../shared/utils/sensitiveValues'

// Python's `[^\W\d_]`: the letters and the numbers that are no decimal digit.
const LETTER = String.raw`[\p{L}\p{Nl}\p{No}]`
// The marks that may stand inside a word: combining marks, tatweel, soft hyphen, joining and direction marks, variation selectors.
const MARKS = String.raw`\u00ad\u0300-\u036f\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e8\u06ea-\u06ed\u0898-\u089f`
  + String.raw`\u08ca-\u08e1\u08e3-\u08ff\u180e\u2061-\u2065\u206a-\u206f\ufe00-\ufe0f\ufe20-\ufe2f`
// The invisible characters that stand inside a word or alone between two: zero-width space, joiners, direction marks, byte order mark.
const INVISIBLE = String.raw`\u061c\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff`
const ARABIC = String.raw`[\u0600-\u06ff\u0750-\u077f\u0870-\u08ff\ufb50-\ufdff\ufe70-\ufefc]`
const wordShapeWith = (marks: string) => new RegExp(
  [`(?=${ARABIC})${LETTER}`, `(?!${ARABIC})${LETTER}`].map(letter => `${letter}(?:${letter}|[${marks}])*`).join('|'), 'gu',
)
// The two readings of a text: an invisible character belongs to the word around it, or ends it.
const JOINED_WORD = wordShapeWith(MARKS + INVISIBLE)
const SPLIT_WORD = wordShapeWith(MARKS)
const HAS_INVISIBLE = new RegExp(`[${INVISIBLE}]`)
const TATWEEL = 'ـ'
const FAMILIES: Record<string, string> = { ى: 'ي', ی: 'ي', ة: 'ه', ک: 'ك', ٱ: 'ا' }

// Python's `\s`, spelled out because JavaScript's differs.
const SPACE = String.raw`[\t\n\v\f\r \x1c-\x1f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]`
const LINE_BREAK = String.raw`[\n\v\f\r\x85\u2028\u2029]`
const STOP = `[.!?؟؛;…](?=${SPACE})`
const IS_SPACE = new RegExp(`^${SPACE}+$`)
const HAS_LINE_BREAK = new RegExp(LINE_BREAK)
const HAS_STOP = new RegExp(STOP)
const SENTENCE_END = new RegExp(`${LINE_BREAK}|${STOP}`, 'g')

// The words of a text are matched as one line of normalised words, each after a sign saying what stood before it: only spaces,
// something else, or the end of a sentence.
const SPACED = ' '
const APART = '~'
const STOPPED = '|'
const SIGN = `[${SPACED}${APART}${STOPPED}]`
// What may stand between two words of an ordinary phrase, of an English term and of an Arabic term.
const BETWEEN_ORDINARY = `${SPACED}+`
const BETWEEN_ENGLISH = `[${SPACED}${APART}]+`
const BETWEEN_ARABIC = `${BETWEEN_ENGLISH}(?:[^${SPACED}${APART}${STOPPED}]+${BETWEEN_ENGLISH}){0,3}`
const MARKER_WORDS = SENTENCE_WITHHELD.slice(1, -1)
// What an issued token reads as, whatever its payload: one word that no term holds.
const ISSUED_WORD = '0'

const PREFIX = '(?:[وف]?(?:لل|[بكل]?(?:ال)?))'
const PRONOUN = '(?:هما|كما|ها|هم|هن|كم|كن|نا|ي|ك|ه)'
// The dual and the sound plurals; a construct («مصابو الحادث», «ملفاه») drops the final ن.
const NUMBER = '(?:(?:ت?[اي]|و)ن?|ات)'
const ENDING = `(?:${NUMBER}${PRONOUN}?|ت?${PRONOUN}|وا|ت)`

function normalise(word: string): string {
  const letters = word.normalize('NFKD').replace(/\P{L}/gu, '').replaceAll(TATWEEL, '')
  return letters.toLowerCase().replace(/[ىیةکٱ]/g, letter => FAMILIES[letter]!)
}

/** The pattern of one word of a term after its prefix, from the way it is written. */
function wordPattern(written: string): string {
  const word = normalise(written)
  if (/^[a-z]+$/.test(word)) return `${word}(?:s|es)?`
  const stem = word.slice(0, -1)
  const last = written.at(-1)
  if (last === 'ة') return `${stem}(?:ه|ت${ENDING}|ات${PRONOUN}?)`
  if (last === 'ى') return `${stem}(?:ي|ا${PRONOUN})`
  if (last === 'ء') return `${stem}(?:ء${ENDING}?|[يو]${PRONOUN})`
  return `${word}${ENDING}?`
}

/**
 * The sign before any of `phrases`, which group 1 holds. `between` is what may part the words of a phrase. Only the sign is
 * consumed, so a match hides none that starts at a later word; of the phrases that start at one word, the one with the most
 * words is taken.
 */
function phrasesPattern(phrases: { phrase: string; between: string }[]): RegExp {
  const patterns = phrases.map(({ phrase, between }) => ({ phrase, between, words: phrase.split(' ') }))
    .sort((left, right) => right.words.length - left.words.length || right.phrase.length - left.phrase.length)
    .map(({ words, between }) => words.map(wordPattern).join(between + PREFIX))
  return new RegExp(`${SIGN}(?=(${PREFIX}(?:${patterns.join('|')}))(?:${SIGN}|$))`, 'g')
}

const apartBy = (between: string) => (phrase: string) => ({ phrase, between })
const TERMS = phrasesPattern(Object.values(listed.terms).flatMap(({ ar, en }) => [...ar.map(apartBy(BETWEEN_ARABIC)), ...en.map(apartBy(BETWEEN_ENGLISH))]))
const ORDINARY = phrasesPattern(listed.ordinary.map(apartBy(BETWEEN_ORDINARY)))

function signOf(gap: string): string {
  if (HAS_STOP.test(gap)) return STOPPED
  return IS_SPACE.test(gap) && !HAS_LINE_BREAK.test(gap) ? SPACED : APART
}

/** How many of `sorted` (ascending) are at most `value`. */
function countUpTo(sorted: number[], value: number): number {
  let low = 0
  let high = sorted.length
  while (low < high) {
    const middle = (low + high) >>> 1
    if (sorted[middle]! <= value) low = middle + 1
    else high = middle
  }
  return low
}

/** Where `phrases` match in a line of signed words, ascending by start. */
const phraseSpans = (line: string, phrases: RegExp): Span[] => (
  Array.from(line.matchAll(phrases), match => ({ start: match.index, end: match.index + 1 + match[1]!.length }))
)

/** Every sensitive term of `text`, its words read by `wordShape`, that no ordinary phrase holds whole. */
function termSpans(text: string, issued: Span[], wordShape: RegExp): Span[] {
  const words: Span[] = []
  const known = new Map<string, string>()
  const parts: string[] = []
  const offsets: number[] = []
  let length = 0
  let previous = 0
  let token = 0
  for (const { 0: written, index: start } of text.matchAll(wordShape)) {
    const end = start + written.length
    while (token < issued.length && issued[token]!.end <= start) token += 1
    const inside = issued[token] !== undefined && start >= issued[token]!.start
    if (inside && previous > issued[token]!.start) {
      previous = end
      continue
    }
    const word = inside ? ISSUED_WORD : known.get(written) ?? normalise(written)
    if (!inside) known.set(written, word)
    const part = signOf(text.slice(previous, start)) + word
    words.push({ start, end })
    offsets.push(length)
    parts.push(part)
    length += part.length
    previous = end
  }
  // No term reaches across a sentence already withheld: its marker may hold fewer words than the sentence did.
  const line = parts.join('').replaceAll(MARKER_WORDS, STOPPED.padEnd(MARKER_WORDS.length, '0'))
  const ordinary = phraseSpans(line, ORDINARY)
  let passed = 0
  let ordinaryEnd = 0
  return phraseSpans(line, TERMS).filter(({ start, end }) => {
    while (passed < ordinary.length && ordinary[passed]!.start <= start) {
      ordinaryEnd = Math.max(ordinaryEnd, ordinary[passed]!.end)
      passed += 1
    }
    return end > ordinaryEnd
  }).map(({ start, end }) => ({
    start: words[countUpTo(offsets, start) - 1]!.start,
    end: words[countUpTo(offsets, end - 1) - 1]!.end,
  }))
}

/** Every sentence of `text` without the spaces around it, ascending. */
function sentenceSpans(text: string): Span[] {
  const spans: Span[] = []
  let from = 0
  for (const to of [...Array.from(text.matchAll(SENTENCE_END), match => match.index + 1), text.length]) {
    let start = from
    let end = to
    while (start < end && IS_SPACE.test(text[start]!)) start += 1
    while (end > start && IS_SPACE.test(text[end - 1]!)) end -= 1
    if (start < end) spans.push({ start, end })
    from = to
  }
  return spans
}

/**
 * `text` with every sentence that carries a sensitive term replaced by the marker. The text inside an `issued` span (the
 * tokens this server issued, ascending) is never read as a term.
 */
export function withholdSentences(text: string, issued: Span[] = []): string {
  const readings = HAS_INVISIBLE.test(text) ? [JOINED_WORD, SPLIT_WORD] : [JOINED_WORD]
  const terms = readings.flatMap(wordShape => termSpans(text, issued, wordShape))
  if (terms.length === 0) return text
  const sentences = sentenceSpans(text)
  const starts = sentences.map(({ start }) => start)
  const withheld = new Set<Span>()
  for (const { start, end } of terms) {
    for (const sentence of sentences.slice(countUpTo(starts, start) - 1, countUpTo(starts, end - 1))) withheld.add(sentence)
  }
  return replaceSpans(text, sentences.filter(sentence => withheld.has(sentence)), () => SENTENCE_WITHHELD)
}

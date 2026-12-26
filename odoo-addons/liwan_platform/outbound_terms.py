# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The outbound data policy's sentence scan (spec 2026-11-04 §6.12, layer 2) and the one entry point for text that Odoo sends
toward a provider: ``protect_outbound`` withholds every sentence that carries a sensitive term, then every value with a
fixed shape (``outbound_scan``).

The terms are ``data/sensitive_terms.json``: per category, in the plain written form without an article. The Nuxt server
runs the same scan over the same list (``apps/web/server/utils/ai/sensitiveTerms.ts``); ``tests/outbound_term_cases.json``
holds the cases both are tested against. How a term is found:

* A word is a run of letters of one script, Arabic or not, with the marks inside it. It is compared by its letters alone:
  compatibility forms unfolded, diacritics, tatweel and invisible characters dropped, lowercase, and one letter for the
  forms people mix up (alef maqsura and ya, ta marbuta and ha, the Persian ya and kaf).
* An Arabic word takes the prefixes, the number, case and verb endings and the pronoun suffixes. A final ة, ى or ء changes
  before a suffix as Arabic writes it. An English word takes a plural s or es; any other form is listed.
* Between the words of a term may stand spaces, punctuation and line breaks, never the end of a sentence. Between those of an
  Arabic term may also stand up to three other words, since Arabic names the person there: «ملف الموظف أحمد العتيبي الطبي».
* An invisible character (zero-width space or joiner, direction mark) may stand inside a word or in place of the space between
  two: the text is read both ways, and a term found in either reading counts.
* A term that lies whole inside an ordinary phrase of the list, with only spaces between the words of the phrase, is no term.
  One that shares only some of its words with the phrase still counts.

A withheld sentence is replaced whole and nothing restores it. The scan errs towards withholding, and it knows words only:
a fact told without a listed term passes.
"""
import json
import re
import unicodedata
from bisect import bisect_right
from pathlib import Path

from .outbound_scan import _replace_spans, withhold_text

MARKER = '[sensitive text withheld]'
_MARKER_WORDS = MARKER.strip('[]')
_TERMS_FILE = Path(__file__).parent / 'data' / 'sensitive_terms.json'

_LETTER = r'[^\W\d_]'
# The marks that may stand inside a word: combining marks, tatweel, soft hyphen, joining and direction marks, variation selectors.
_MARKS = (
    r'\u00ad\u0300-\u036f\u0610-\u061a\u0640\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e8\u06ea-\u06ed\u0898-\u089f'
    r'\u08ca-\u08e1\u08e3-\u08ff\u180e\u2061-\u2065\u206a-\u206f\ufe00-\ufe0f\ufe20-\ufe2f'
)
# The invisible characters that stand inside a word or alone between two: zero-width space, joiners, direction marks, byte order mark.
_INVISIBLE = r'\u061c\u200b-\u200f\u202a-\u202e\u2060\u2066-\u2069\ufeff'
_ARABIC = r'[\u0600-\u06ff\u0750-\u077f\u0870-\u08ff\ufb50-\ufdff\ufe70-\ufefc]'


def _word_shape(marks):
    return re.compile('|'.join(
        f'{letter}(?:{letter}|[{marks}])*' for letter in (f'(?={_ARABIC}){_LETTER}', f'(?!{_ARABIC}){_LETTER}')
    ))


# The two readings of a text: an invisible character belongs to the word around it, or ends it.
_JOINED_WORD = _word_shape(_MARKS + _INVISIBLE)
_SPLIT_WORD = _word_shape(_MARKS)
_HAS_INVISIBLE = re.compile(f'[{_INVISIBLE}]')
_TATWEEL = '\u0640'
_FAMILIES = str.maketrans({'ى': 'ي', 'ی': 'ي', 'ة': 'ه', 'ک': 'ك', 'ٱ': 'ا'})

_LINE_BREAK = r'[\n\v\f\r\x85\u2028\u2029]'
_HAS_LINE_BREAK = re.compile(_LINE_BREAK)
_SENTENCE_STOP = re.compile(r'[.!?؟؛;…](?=\s)')
_SENTENCE_END = re.compile(rf'{_LINE_BREAK}|{_SENTENCE_STOP.pattern}')

# The words of a text are matched as one line of normalised words, each after a sign saying what stood before it: only spaces,
# something else, or the end of a sentence.
_SPACED, _APART, _STOPPED = ' ', '~', '|'
_SIGN = f'[{_SPACED}{_APART}{_STOPPED}]'
# What may stand between two words of an ordinary phrase, of an English term and of an Arabic term.
_BETWEEN_ORDINARY = f'{_SPACED}+'
_BETWEEN_ENGLISH = f'[{_SPACED}{_APART}]+'
_BETWEEN_ARABIC = f'{_BETWEEN_ENGLISH}(?:[^{_SPACED}{_APART}{_STOPPED}]+{_BETWEEN_ENGLISH}){{0,3}}'

_PREFIX = '(?:[وف]?(?:لل|[بكل]?(?:ال)?))'
_PRONOUN = '(?:هما|كما|ها|هم|هن|كم|كن|نا|ي|ك|ه)'
# The dual and the sound plurals; a construct («مصابو الحادث», «ملفاه») drops the final ن.
_NUMBER = '(?:(?:ت?[اي]|و)ن?|ات)'
_ENDING = f'(?:{_NUMBER}{_PRONOUN}?|ت?{_PRONOUN}|وا|ت)'


def _normalise(word):
    letters = (char for char in unicodedata.normalize('NFKD', word) if char.isalpha() and char != _TATWEEL)
    return ''.join(letters).lower().translate(_FAMILIES)


def _word_pattern(written):
    """The pattern of one word of a term after its prefix, from the way it is written."""
    word = _normalise(written)
    if word.isascii():
        return f'{word}(?:s|es)?'
    stem, last = word[:-1], written[-1]
    if last == 'ة':
        return f'{stem}(?:ه|ت{_ENDING}|ات{_PRONOUN}?)'
    if last == 'ى':
        return f'{stem}(?:ي|ا{_PRONOUN})'
    if last == 'ء':
        return f'{stem}(?:ء{_ENDING}?|[يو]{_PRONOUN})'
    return f'{word}{_ENDING}?'


def _phrases_pattern(phrases):
    """The sign before any of ``phrases``, which group 1 holds. Each is ``(phrase, between)``: its words, and what may part them.

    Only the sign is consumed, so a match hides none that starts at a later word; of the phrases that start at one word, the
    one with the most words is taken.
    """
    patterns = (
        f'{between}{_PREFIX}'.join(map(_word_pattern, phrase.split()))
        for phrase, between in sorted(phrases, key=lambda item: (len(item[0].split()), len(item[0])), reverse=True)
    )
    return re.compile(f'{_SIGN}(?=({_PREFIX}(?:{"|".join(patterns)}))(?:{_SIGN}|$))')


def _read_patterns():
    listed = json.loads(_TERMS_FILE.read_text(encoding='utf-8'))
    between = {'ar': _BETWEEN_ARABIC, 'en': _BETWEEN_ENGLISH}
    terms = [
        (term, between[language])
        for languages in listed['terms'].values() for language, written in languages.items() for term in written
    ]
    return _phrases_pattern(terms), _phrases_pattern([(phrase, _BETWEEN_ORDINARY) for phrase in listed['ordinary']])


_TERMS, _ORDINARY = _read_patterns()


def _sign_of(gap):
    if _SENTENCE_STOP.search(gap):
        return _STOPPED
    return _SPACED if gap.isspace() and not _HAS_LINE_BREAK.search(gap) else _APART


def _term_spans(text, word_shape):
    """The ``(start, end)`` of every sensitive term of ``text``, its words read by ``word_shape``, that no ordinary phrase holds whole."""
    words = list(word_shape.finditer(text))
    known = {}
    parts = []
    offsets = []
    length = previous = 0
    for word in words:
        written = word.group()
        if written not in known:
            known[written] = _normalise(written)
        part = _sign_of(text[previous:word.start()]) + known[written]
        offsets.append(length)
        parts.append(part)
        length += len(part)
        previous = word.end()
    # No term reaches across a sentence already withheld: its marker may hold fewer words than the sentence did.
    line = ''.join(parts).replace(_MARKER_WORDS, _STOPPED.ljust(len(_MARKER_WORDS), '0'))
    ordinary = [(match.start(), match.end(1)) for match in _ORDINARY.finditer(line)]
    spans = []
    passed = ordinary_end = 0
    for match in _TERMS.finditer(line):
        start, end = match.start(), match.end(1)
        while passed < len(ordinary) and ordinary[passed][0] <= start:
            ordinary_end = max(ordinary_end, ordinary[passed][1])
            passed += 1
        if end > ordinary_end:
            spans.append((words[bisect_right(offsets, start) - 1].start(), words[bisect_right(offsets, end - 1) - 1].end()))
    return spans


def _sentence_spans(text):
    """The ``(start, end)`` of every sentence of ``text`` without the spaces around it, ascending."""
    spans = []
    start = 0
    for end in [*(match.end() for match in _SENTENCE_END.finditer(text)), len(text)]:
        sentence = text[start:end]
        stripped = sentence.strip()
        if stripped:
            first = start + len(sentence) - len(sentence.lstrip())
            spans.append((first, first + len(stripped)))
        start = end
    return spans


def withhold_sentences(text):
    """``text`` with every sentence that carries a sensitive term replaced by the marker."""
    readings = (_JOINED_WORD, _SPLIT_WORD) if _HAS_INVISIBLE.search(text) else (_JOINED_WORD,)
    terms = [span for word_shape in readings for span in _term_spans(text, word_shape)]
    if not terms:
        return text
    sentences = _sentence_spans(text)
    starts = [start for start, _end in sentences]
    withheld = sorted({
        index for start, end in terms
        for index in range(bisect_right(starts, start) - 1, bisect_right(starts, end - 1))
    })
    return _replace_spans(text, [(*sentences[index], MARKER) for index in withheld])


def protect_outbound(text):
    """One text as it may leave toward a provider: sensitive sentences withheld first, then values with a fixed shape.

    A term glued to an email or an IBAN by a soft hyphen reads as one word with it, and shows only once the marker stands
    there, so the sentences are scanned again after the values.
    """
    return withhold_sentences(withhold_text(withhold_sentences(text)))

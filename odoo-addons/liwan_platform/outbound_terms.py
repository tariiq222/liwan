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
* An Arabic word takes the prefixes, the number and case endings and the pronoun suffixes. A final ة, ى or ء changes before
  a suffix as Arabic writes it.
* The words of a term may be apart by anything but the end of a sentence; a line break between them is not one.
* The ordinary phrases of the list are set aside first, when only spaces stand between their words.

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
_TERMS_FILE = Path(__file__).parent / 'data' / 'sensitive_terms.json'

_LETTER = r'[^\W\d_]'
# The marks that may stand inside a word: combining marks, tatweel, soft hyphen, joining and direction marks, variation selectors.
_MARK = (
    r'[\u00ad\u0300-\u036f\u0610-\u061a\u061c\u0640\u064b-\u065f\u0670\u06d6-\u06dc\u06df-\u06e8\u06ea-\u06ed\u0898-\u089f'
    r'\u08ca-\u08e1\u08e3-\u08ff\u180e\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufe00-\ufe0f\ufe20-\ufe2f\ufeff]'
)
_ARABIC = r'[\u0600-\u06ff\u0750-\u077f\u0870-\u08ff\ufb50-\ufdff\ufe70-\ufefc]'
_WORD = re.compile('|'.join(
    f'{letter}(?:{letter}|{_MARK})*' for letter in (f'(?={_ARABIC}){_LETTER}', f'(?!{_ARABIC}){_LETTER}')
))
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

_PREFIX = '(?:[وف]?(?:لل|[بكل]?(?:ال)?))'
_PRONOUN = '(?:هما|كما|ها|هم|هن|كم|كن|نا|ي|ك|ه)'
_PLURAL = '(?:ان|ون|ين|ات)'
_ENDING = f'(?:{_PLURAL}{_PRONOUN}?|{_PRONOUN}|ا)'


def _normalise(word):
    letters = (char for char in unicodedata.normalize('NFKD', word) if char.isalpha() and char != _TATWEEL)
    return ''.join(letters).lower().translate(_FAMILIES)


def _word_pattern(written):
    """The pattern of one word of a term after its prefix, from the way it is written."""
    word = _normalise(written)
    if word.isascii():
        return word
    stem, last = word[:-1], written[-1]
    if last == 'ة':
        return f'{stem}(?:ه|ت{_ENDING}|ات{_PRONOUN}?)'
    if last == 'ى':
        return f'{stem}(?:ي|ا{_PRONOUN})'
    if last == 'ء':
        return f'{stem}(?:ء{_ENDING}?|[يو]{_PRONOUN})'
    return f'{word}{_ENDING}?'


def _phrases_pattern(phrases, between):
    """Any of ``phrases`` with the sign before it, the longest first, its words apart by the signs of ``between``."""
    patterns = (
        f'[{between}]+{_PREFIX}'.join(map(_word_pattern, phrase.split()))
        for phrase in sorted(phrases, key=len, reverse=True)
    )
    return re.compile(f'{_SIGN}{_PREFIX}(?:{"|".join(patterns)})(?={_SIGN}|$)')


def _read_patterns():
    listed = json.loads(_TERMS_FILE.read_text(encoding='utf-8'))
    terms = [term for languages in listed['terms'].values() for written in languages.values() for term in written]
    return _phrases_pattern(terms, _SPACED + _APART), _phrases_pattern(listed['ordinary'], _SPACED)


_TERMS, _ORDINARY = _read_patterns()


def _sign_of(gap):
    if _SENTENCE_STOP.search(gap):
        return _STOPPED
    return _SPACED if gap.isspace() and not _HAS_LINE_BREAK.search(gap) else _APART


def _term_spans(text):
    """The ``(start, end)`` of every sensitive term of ``text``, ascending and non-overlapping."""
    words = list(_WORD.finditer(text))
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
    line = _ORDINARY.sub(lambda match: _STOPPED * len(match.group()), ''.join(parts))
    return [
        (words[bisect_right(offsets, match.start()) - 1].start(), words[bisect_right(offsets, match.end() - 1) - 1].end())
        for match in _TERMS.finditer(line)
    ]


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
    terms = _term_spans(text)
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

    A term glued to an email or an IBAN by an invisible mark reads as one word with it, and shows only once the marker stands
    there, so the sentences are scanned again after the values.
    """
    return withhold_sentences(withhold_text(withhold_sentences(text)))

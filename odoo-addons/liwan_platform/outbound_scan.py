# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The outbound data policy's content scan (spec 2026-11-04 §6.12, layer 2) for text that Odoo itself sends toward a
provider: a port of the patterns of ``apps/web/shared/utils/sensitiveValues.ts``, so the knowledge chunks that leave in the
indexing queue are scanned exactly as a tool result is. Keep the patterns of the two in step: ``tests/outbound_cases.json``
holds the cases both are tested against. Odoo holds no token key, so here every kind is withheld with its marker; the Nuxt
server turns phone numbers and emails of a live run into tokens it restores, which indexed text never needs.

Every value with a fixed shape that the policy withholds is replaced by a marker naming its kind. A pattern errs towards
withholding: a few extra characters withheld are better than a value sent.
"""
import re

MARKERS = {
    'national_id': '[national_id withheld]',
    'iban': '[iban withheld]',
    'card': '[card withheld]',
    'phone': '[phone withheld]',
    'email': '[email withheld]',
}

# Arabic-Indic and Extended Arabic-Indic digits are scanned as their Latin digits: one character each, so indices stay put.
_ARABIC_DIGITS = re.compile(r'[\u0660-\u0669\u06f0-\u06f9]')
# A separator inside a written number: a space (no-break included), a dot or a hyphen.
_SEP = r'[\s.\-]?'
# The ASCII digit and the Unicode letter, as the TypeScript patterns spell them (\d and \p{L}); Python's \d is wider.
_DIGIT = '[0-9]'
_LETTER = r'[^\W\d_]'
_ALNUM = r'[^\W_]'

# The leading digits the card networks issue (Visa, Mastercard, Amex, Diners, JCB, Discover, UnionPay, Maestro, mada). With
# the Luhn rule it keeps timestamps, dated references and phone numbers through.
_CARD_PREFIX = re.compile(r'4|5|6|3[04-8]|2[2-7]|9682')
_GROUP_BREAK = re.compile(r'[\s.\-]')


def latin_digits(text):
    return _ARABIC_DIGITS.sub(lambda match: str(ord(match.group()) & 0xF), text)


def _passes_luhn(digits):
    """The Luhn rule: every second digit from the right is doubled and the digit sum is a multiple of ten."""
    total = 0
    for index, char in enumerate(reversed(digits)):
        digit = int(char)
        doubled = digit * 2 if index % 2 == 1 else digit
        total += doubled - 9 if doubled > 9 else doubled
    return total % 10 == 0


def is_saudi_id(digits):
    """The check digit of a Saudi national ID or iqama number (the Luhn rule on ten digits): it keeps ordinary numbers through."""
    return len(digits) == 10 and _passes_luhn(digits)


def _is_card_number(digits):
    return 13 <= len(digits) <= 19 and bool(_CARD_PREFIX.match(digits)) and _passes_luhn(digits)


def _is_iban(value):
    """The ISO 13616 check: the first four characters moved to the end and letters read as 10 to 35, the number is 1 modulo 97."""
    if not 15 <= len(value) <= 34:
        return False
    remainder = 0
    for char in value[4:] + value[:4]:
        number = int(char, 36)
        remainder = (remainder * (100 if number > 9 else 10) + number) % 97
    return remainder == 1


def _checked_length(written, holds):
    """How much of ``written`` holds up: all of it, or what is left once the groups that only followed the value are cut off. 0: none."""
    ends = [match.start() for match in _GROUP_BREAK.finditer(written)] + [len(written)]
    return next((end for end in reversed(ends) if holds(_GROUP_BREAK.sub('', written[:end]))), 0)


# Order matters: an IBAN contains digit runs and an email may contain one, so the longer shapes are withheld first. Every
# part of the email is bounded (RFC 5321 sizes), so a long run without a match costs linear time, not quadratic. A shape
# with a check is taken only when it passes.
_PATTERNS = (
    ('email', re.compile(
        rf'(?:{_ALNUM}|[._%+\-]){{1,64}}@(?:{_ALNUM}|-){{1,63}}(?:\.(?:{_ALNUM}|-){{1,63}}){{0,8}}\.{_LETTER}{{2,24}}',
    ), None),
    # A Saudi IBAN is withheld on its shape alone; any other country's needs its check digits.
    ('iban', re.compile(rf'SA{_SEP}{_DIGIT}{_SEP}{_DIGIT}(?:{_SEP}[0-9A-Z]){{20}}', re.IGNORECASE), None),
    ('iban', re.compile(
        rf'(?<![0-9A-Za-z])[A-Z]{{2}}{_DIGIT}{{2}}(?:[\s\-]?[0-9A-Z]){{11,30}}(?![0-9A-Za-z])',
    ), _is_iban),
    # A card as it is printed (fours, or 4-6-5 and 4-6-4) or typed without breaks.
    ('card', re.compile(
        rf'(?<![0-9A-Za-z+])(?:{_DIGIT}{{4}}([\s\-]){_DIGIT}{{4}}\1{_DIGIT}{{4}}\1{_DIGIT}{{1,4}}(?:\1{_DIGIT}{{3}})?'
        rf'|{_DIGIT}{{4}}([\s\-]){_DIGIT}{{6}}\2{_DIGIT}{{4,5}}|{_DIGIT}{{13,19}})(?![0-9A-Za-z])',
    ), _is_card_number),
    # Saudi mobile (05) and landline (011 to 017) numbers, with or without the country code.
    ('phone', re.compile(
        rf'(?<![0-9+])(?:\(?(?:\+|00)?966\)?{_SEP}(?:\(?0\)?{_SEP})?(?:5{_SEP}{_DIGIT}|1{_SEP}[1-467])'
        rf'|05{_SEP}{_DIGIT}|\(01[1-467]\)|01[1-467])(?:{_SEP}{_DIGIT}){{7}}(?!{_DIGIT})',
    ), None),
    # Any other number written in the international (E.164) form: a plus, then 8 to 15 digits.
    ('phone', re.compile(rf'(?<![0-9A-Za-z+])\(?\+[1-9](?:[\s.\-()]{{0,2}}{_DIGIT}){{7,14}}(?!{_DIGIT})'), None),
    ('national_id', re.compile(rf'(?<!{_DIGIT})[12](?:{_SEP}{_DIGIT}){{9}}(?!{_DIGIT})'), is_saudi_id),
)


def _replace_spans(text, spans, marker):
    """``text`` with each span (ascending, non-overlapping) replaced by ``marker``, built in one pass whatever the number of spans."""
    parts = []
    cursor = 0
    for start, end in spans:
        parts.append(text[cursor:start])
        parts.append(marker)
        cursor = end
    parts.append(text[cursor:])
    return ''.join(parts)


def withhold_text(text):
    """One text with every withheld value replaced by its marker."""
    scanned = latin_digits(text)
    output = text
    for kind, pattern, holds in _PATTERNS:
        if kind == 'email' and '@' not in scanned:
            continue
        spans = []
        for match in pattern.finditer(scanned):
            length = _checked_length(match.group(), holds) if holds else len(match.group())
            if length:
                spans.append((match.start(), match.start() + length))
        if not spans:
            continue
        # Both strings change together (same spans, same marker), so their indices stay aligned for the next pattern.
        output = _replace_spans(output, spans, MARKERS[kind])
        scanned = _replace_spans(scanned, spans, MARKERS[kind])
    return output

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
# The characters read as a space, spelled out because ``\s`` differs between JavaScript and Python: the whitespace of both
# and the invisible direction and joining marks that sit inside numbers in right-to-left text.
_SPACE = r'\t\n\v\f\r \x1c-\x1f\x85\xa0\u061c\u1680\u2000-\u200f\u2028-\u202f\u205f-\u2069\u3000\ufeff'
# A separator inside a written number: a space, a dot or a hyphen; between the groups of an IBAN or a card a slash too.
_SEP = rf'[{_SPACE}.\-]?'
_BREAK = rf'[{_SPACE}.\-/]'
_GROUP_BREAK = re.compile(_BREAK)
# The ASCII digit and the Unicode letter, as the TypeScript patterns spell them; Python's \d is wider.
_DIGIT = '[0-9]'
_LETTER = r'[^\W\d_]'
_ALNUM = r'[^\W_]'
_E164_DIGITS = rf'[1-9](?:[{_SPACE}.\-()]{{0,2}}{_DIGIT}){{7,14}}(?!{_DIGIT})'

# The leading digits the card networks issue (Visa, Mastercard, Amex, Diners, JCB, Discover, UnionPay, Maestro, mada). With
# the Luhn rule it keeps timestamps, dated references and phone numbers through.
_CARD_PREFIX = re.compile(r'4|5|6|3[04-8]|2[2-7]|9682')
# The IBAN length of each country of the ISO 13616 registry.
_IBAN_REGISTRY = (
    'AD24 AE23 AL28 AT20 AZ28 BA20 BE16 BG22 BH22 BI27 BR29 BY28 CH21 CR22 CY28 CZ24 DE22 DJ27 DK18 DO28 EE20 EG29 ES24 '
    'FI18 FK18 FO18 FR27 GB22 GE22 GI23 GL18 GR27 GT28 HN28 HR21 HU28 IE22 IL23 IQ23 IS26 IT27 JO30 KW30 KZ20 LB28 LC32 '
    'LI21 LT20 LU20 LV21 LY25 MC27 MD24 ME22 MK19 MN20 MR27 MT31 MU30 NI28 NL18 NO15 OM23 PK24 PL28 PS29 PT25 QA29 RO24 '
    'RS22 RU33 SA24 SC31 SD18 SE24 SI19 SK24 SM27 SO23 ST25 SV28 TL23 TN24 TR26 UA29 VA22 VG24 XK20 YE30'
)
_IBAN_LENGTHS = {entry[:2]: int(entry[2:]) for entry in _IBAN_REGISTRY.split()}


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


def _passes_iban_check(value):
    """The ISO 13616 check: the first four characters moved to the end and letters read as 10 to 35, the number is 1 modulo 97."""
    remainder = 0
    for char in value[4:] + value[:4]:
        number = int(char, 36)
        remainder = (remainder * (100 if number > 9 else 10) + number) % 97
    return remainder == 1


def _listed_iban_length(written):
    """How much of ``written`` is a listed country's IBAN: as many characters as it writes, with check digits that hold. 0: none."""
    length = _IBAN_LENGTHS.get(written[:2].upper())
    if not length:
        return 0
    value = ''
    end = 0
    while end < len(written) and len(value) < length:
        if not _GROUP_BREAK.match(written[end]):
            value += written[end]
        end += 1
    return end if len(value) == length and _passes_iban_check(value) else 0


def _checked_length(written, holds):
    """How much of ``written`` holds up: all of it, or what is left once the groups that only followed the value are cut off. 0: none."""
    ends = [match.start() for match in _GROUP_BREAK.finditer(written)] + [len(written)]
    return next((end for end in reversed(ends) if holds(_GROUP_BREAK.sub('', written[:end]))), 0)


def _is_unlisted_iban(value):
    return 15 <= len(value) <= 34 and _passes_iban_check(value)


def _unlisted_iban_length(written):
    """A country the table does not list: any length ISO 13616 allows, with check digits that hold. 0: none, or a listed country."""
    return 0 if written[:2] in _IBAN_LENGTHS else _checked_length(written, _is_unlisted_iban)


def _card_length(written):
    return _checked_length(written, _is_card_number)


def _saudi_id_length(written):
    return len(written) if is_saudi_id(_GROUP_BREAK.sub('', written)) else 0


# Order matters: an IBAN contains digit runs and an email may contain one, so the longer shapes are withheld first. A
# pattern with a capture is a lookahead, tried at every start, so a candidate that fails its check hides no value inside it.
# A kind of None is set aside, not withheld. The third item answers how much of a candidate is a value.
_PATTERNS = (
    # Every part is bounded (RFC 5321 sizes), so a long run without a match costs linear time, not quadratic.
    ('email', re.compile(
        rf'(?:{_ALNUM}|[._%+\-]){{1,64}}@(?:{_ALNUM}|-){{1,63}}(?:\.(?:{_ALNUM}|-){{1,63}}){{0,8}}\.{_LETTER}{{2,24}}',
    ), None),
    # A Saudi IBAN is withheld on its shape alone: written in digits, glued to other text included; with letters, when no
    # letter leads it, so a word ending in "sa" starts none.
    ('iban', re.compile(
        rf'(?<![A-Za-z])[Ss][Aa](?:{_BREAK}?{_DIGIT}){{2}}(?:{_BREAK}?[0-9A-Za-z]){{20}}|[Ss][Aa](?:{_BREAK}?{_DIGIT}){{22}}',
    ), None),
    # Another country's needs its length and check digits, in any case.
    ('iban', re.compile(
        rf'(?<![0-9A-Za-z])(?=([A-Za-z]{{2}}{_DIGIT}{{2}}(?:{_BREAK}?[0-9A-Za-z]){{11,30}}))',
    ), _listed_iban_length),
    # A country the table lacks is read in capitals only, ending a word: with no length to hold it to, words would pass for one.
    ('iban', re.compile(
        rf'(?<![0-9A-Za-z])(?=([A-Z]{{2}}{_DIGIT}{{2}}(?:{_BREAK}?[0-9A-Z]){{11,30}}(?![0-9A-Za-z])))',
    ), _unlisted_iban_length),
    # Dates and times are set aside: their digits would otherwise read as an identity or a phone number. A date that goes on
    # into more digits, or after a space into two that are no hour, is the head of a longer number, not a date.
    (None, re.compile(
        r'(?<![0-9])(?:(?:19|20)[0-9]{2}[\-/.](?:0[1-9]|1[0-2])[\-/.](?:0[1-9]|[12][0-9]|3[01])'
        r'|(?:0[1-9]|[12][0-9]|3[01])[\-/.](?:0[1-9]|1[0-2])[\-/.](?:19|20)[0-9]{2})(?![\-/.]?[0-9])'
        rf'(?![{_SPACE}](?!(?:[01][0-9]|2[0-3])(?![0-9]))[0-9]{_SEP}[0-9](?![\-/.]?[0-9]))'
        r'|(?<![0-9])(?:[01][0-9]|2[0-3]):[0-5][0-9](?::[0-5][0-9])?(?![0-9])',
    ), None),
    # A card in groups of four digits or more (the last may be shorter), or without breaks. After a plus, only a number too
    # long to be a phone.
    ('card', re.compile(
        rf'(?<![0-9])(?:(?<!\+)|(?=[0-9]{{16}}))(?=([0-9]{{4,19}}(?:{_BREAK}[0-9]{{4,15}}){{0,3}}'
        rf'(?:{_BREAK}[0-9]{{1,3}})?(?![0-9])))',
    ), _card_length),
    # Saudi mobile (05) and landline (011 to 017) numbers, with or without the country code.
    ('phone', re.compile(
        rf'(?<![0-9+])(?:\(?(?:\+|00)?966\)?{_SEP}(?:\(?0\)?{_SEP})?(?:5{_SEP}{_DIGIT}|1{_SEP}[1-467])'
        rf'|05{_SEP}{_DIGIT}|\(05[0-9]\)|\(01[1-467]\)|01[1-467])(?:{_SEP}{_DIGIT}){{7}}(?!{_DIGIT})',
    ), None),
    # The same written with slashes, in its usual grouping only: a slash elsewhere belongs to a date or a reference.
    ('phone', re.compile(r'(?<![0-9+/])0(?:5[0-9]|1[1-467])/[0-9]{3}/[0-9]{4}(?![0-9])'), None),
    # Any other international number: 8 to 15 digits after a plus, or after the 00 prefix.
    ('phone', re.compile(rf'(?<![0-9A-Za-z+])\(?\+{_E164_DIGITS}'), None),
    ('phone', re.compile(rf'(?<![0-9A-Za-z+])(?<![0-9][.,])\(?00{_SEP}{_E164_DIGITS}'), None),
    ('national_id', re.compile(rf'(?<!{_DIGIT})[12](?:{_SEP}{_DIGIT}){{9}}(?!{_DIGIT})'), _saudi_id_length),
)


def _replace_spans(text, spans):
    """``text`` with each ``(start, end, replacement)`` (ascending, non-overlapping) applied, built in one pass."""
    parts = []
    cursor = 0
    for start, end, replacement in spans:
        parts.append(text[cursor:start])
        parts.append(replacement)
        cursor = end
    parts.append(text[cursor:])
    return ''.join(parts)


def _found_spans(pattern, accept, scanned):
    """The ``(start, end)`` of every value one pattern finds, ascending and non-overlapping."""
    taken = 0
    spans = []
    for match in pattern.finditer(scanned):
        if match.start() < taken:
            continue
        written = match.group(1) if pattern.groups else match.group()
        length = accept(written) if accept else len(written)
        if length:
            taken = match.start() + length
            spans.append((match.start(), taken))
    return spans


def withhold_text(text):
    """One text with every withheld value replaced by its marker."""
    scanned = latin_digits(text)
    withheld = []
    for kind, pattern, accept in _PATTERNS:
        if kind == 'email' and '@' not in scanned:
            continue
        spans = _found_spans(pattern, accept, scanned)
        if not spans:
            continue
        # A taken span is masked by a filler of its length, so indices stay aligned and no later pattern matches inside it.
        scanned = _replace_spans(scanned, [(start, end, '\0' * (end - start)) for start, end in spans])
        if kind:
            withheld += [(start, end, MARKERS[kind]) for start, end in spans]
    return _replace_spans(text, sorted(withheld))

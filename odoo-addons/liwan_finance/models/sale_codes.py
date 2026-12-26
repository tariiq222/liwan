# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Which codes the sales journals of one establishment may carry together.

Stock numbers the first document of a journal after its code, a credit note after ``R`` and the code and a debit note after ``D``
and the code (``_get_starting_sequence`` of ``account`` and ``account_debit_note``), and every later one after the last number of
the journal (``_get_next_sequence_format`` of ``sequence.mixin``), whatever the code is by then. So a journal is known by its code
and by the code of each series it has issued. An establishment is one taxpayer, so no two of its sales documents may carry one
number: a code differs from every other sales code, with either prefix too. Plain functions, because the ``pre-`` migration
applies the same rule before the models are loaded.

Known limit: the unique index stops two requests that take one code at the same instant, not two sister branches that take ``X``
and ``RX`` at the same instant.
"""
import re
from itertools import count
from string import digits

# The size of ``account.journal.code``: stock cuts a longer code silently.
CODE_SIZE = 5
CREDIT_PREFIX, DEBIT_PREFIX = NOTE_PREFIXES = ('R', 'D')
CREDIT_TYPES = ('out_refund', 'in_refund')
# The year stock reads at the end of a code (``year`` of ``sequence.mixin``). It takes ``S2025/2026/`` for a range of years and
# writes both anew, so the next number is one of ``S2026/2026/``.
FINAL_YEAR = re.compile(r'(?<!\d)(19|20|21)\d{2}\Z')
# Stands for any final year. PostgreSQL stores no such character, so no code holds it.
ANY_YEAR = '\0'


def issued_code(sequence_prefix, move_type, is_debit_note):
    """The code in the number of a document, from its stored ``sequence_prefix``: ``INV`` of ``INV/2026/``, and of ``RINV/2026/``
    for a credit note. A prefix without ``/`` counts whole; it is empty for a number that is digits only or has none."""
    code = (sequence_prefix or '').partition('/')[0]
    if move_type in CREDIT_TYPES:
        return code.removeprefix(CREDIT_PREFIX)
    return code.removeprefix(DEBIT_PREFIX) if is_debit_note else code


def clashes(code, sale_codes):
    """Whether a journal with ``code`` could issue a number that a journal with one of ``sale_codes`` issues. Codes that differ in
    a final year only count as one."""
    code = FINAL_YEAR.sub(ANY_YEAR, code)
    numbered_alike = {code, *(prefix + code for prefix in NOTE_PREFIXES)}
    if code.startswith(NOTE_PREFIXES):
        numbered_alike.add(code[1:])
    return not numbered_alike.isdisjoint(FINAL_YEAR.sub(ANY_YEAR, sale_code) for sale_code in sale_codes)


def next_free_code(code, sale_codes, company_codes):
    """``code`` with the first number that makes it free: ``INV1``, ``INV2``. A number it already ends with is replaced.

    ``sale_codes`` are the sales codes of the establishment, ``company_codes`` the codes of every journal of the company, which
    stock keeps apart whatever their type.
    """
    stem = code.rstrip(digits) or code
    candidates = (f'{stem[:CODE_SIZE - len(str(number))]}{number}' for number in count(1))
    return next(free for free in candidates if free not in company_codes and not clashes(free, sale_codes))

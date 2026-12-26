# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Which codes the sales journals of one establishment may carry together.

Stock numbers a document after the code of its journal, a credit note after ``R`` and the code and a debit note after ``D`` and
the code (``_get_starting_sequence`` of ``account`` and ``account_debit_note``). An establishment is one taxpayer, so no two of its
sales documents may carry one number: a code differs from every other sales code, with either prefix too. Plain functions, because
the ``pre-`` migration applies the same rule before the models are loaded.
"""
from itertools import count
from string import digits

# The size of ``account.journal.code``: stock cuts a longer code silently.
CODE_SIZE = 5
NOTE_PREFIXES = ('R', 'D')


def clashes(code, sale_codes):
    """Whether a journal with ``code`` could issue a number that a journal with one of ``sale_codes`` issues."""
    numbered_alike = {code, *(prefix + code for prefix in NOTE_PREFIXES)}
    if code.startswith(NOTE_PREFIXES):
        numbered_alike.add(code[1:])
    return not numbered_alike.isdisjoint(sale_codes)


def next_free_code(code, sale_codes, company_codes):
    """``code`` with the first number that makes it free: ``INV1``, ``INV2``. A number it already ends with is replaced.

    ``sale_codes`` are the sales codes of the establishment, ``company_codes`` the codes of every journal of the company, which
    stock keeps apart whatever their type.
    """
    stem = code.rstrip(digits) or code
    candidates = (f'{stem[:CODE_SIZE - len(str(number))]}{number}' for number in count(1))
    return next(free for free in candidates if free not in company_codes and not clashes(free, sale_codes))

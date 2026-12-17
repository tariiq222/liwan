# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A bounded subset of Python regular expressions for the patterns tenants write into reconciliation rules.

The patterns run on text that comes from outside (a bank's payment reference), and Python's ``re`` backtracks, so a
pattern with many independent ways to match can hold a worker for minutes (``a?a?a?...aaa...b``, ``(a|a)(a|a)...b``,
``a{0,20}a{0,20}...b``). There is no linear-time engine here and no new dependency is wanted, so a pattern is accepted
only when a budget of its choices stays under ``MAX_BUDGET``, over a text of at most ``MAX_TEXT`` characters:

* a variable quantifier of any size (``?``, ``*``, ``+``, ``{m,n}``) multiplies the budget by the number of lengths it can
  take within the text (``a?`` 2, ``\\d{1,3}`` 3, ``.*`` 129);
* an alternation adds the budgets of its branches, so ``(?:a|b)`` is 2 and a sequence multiplies its parts; the whole pattern
  is one such alternation, so its top-level branches add up to at most ``MAX_BUDGET`` as well;
* a group repeated a fixed number of times raises its budget to that power (a group without choices counts the repeats), an
  optional group adds one way (skipping it) to its own, and a group with a budget above 1 is never repeated a variable
  number of times (``(a+)+``, ``(a|b)*``);
* a variable repetition that nothing after it can make fail counts 1: the first way it matches ends the search;
* no backreference, lookaround, conditional, comment or inline flag; ``(?:...)`` and ``(?P<name>...)`` only; groups nest at
  most ``MAX_DEPTH`` deep; a repeat count is at most ``MAX_REPEAT``.

Anything else the scanner does not understand is refused. ``MAX_BUDGET`` was set by measurement: ``test_bank_rule_patterns``
tries accepted patterns, generated at random and by hand, from every start position of adversarial texts and keeps the worst
under about 100 ms. A pattern is searched in the first ``MAX_TEXT`` characters of a text only.

``check`` is the validation of a pattern written through the API and the guard before a stored one runs: it answers the
words that complete "the pattern ..." (None when the pattern is accepted), and a pattern that fails it is never compiled
or executed.
"""
import re

MAX_PATTERN = 255
MAX_TEXT = 128
MAX_REPEAT = 100
MAX_DEPTH = 16
MAX_BUDGET = 20000
# The patterns that read an amount (``regex`` lines) one rule may hold: each runs on the reference and the note of every
# statement line the rule is tried on, besides its label pattern.
MAX_REGEX_LINES = 3

_BRACES = re.compile(r'\{([0-9]*)(,([0-9]*))?\}')
_NAMED_GROUP = re.compile(r'\(\?P<[A-Za-z_][A-Za-z0-9_]*>')
_ESCAPES = frozenset('dDwWsSbBAZnrtfvxuU')
_REFUSED_GROUP = 'must not use lookaround, backreferences, conditionals, comments or inline flags'


class UnsafePattern(ValueError):
    """The pattern is outside the accepted subset; the message completes "the pattern ..."."""


def _quantifier(pattern, index):
    """``(min, max or None, next index)`` of the quantifier starting at ``index``, or None when there is none.

    The lazy suffix ``?`` is consumed; a possessive ``+`` is refused (``UnsafePattern``). A ``{`` that is not a
    well-formed repeat is a literal, as in ``re``.
    """
    if index >= len(pattern):
        return None
    char = pattern[index]
    if char == '*':
        low, high, end = 0, None, index + 1
    elif char == '+':
        low, high, end = 1, None, index + 1
    elif char == '?':
        low, high, end = 0, 1, index + 1
    elif char == '{':
        found = _BRACES.match(pattern, index)
        if not found or pattern[index:found.end()] == '{}':
            return None
        low_text, comma, high_text = found.group(1), found.group(2), found.group(3)
        low = int(low_text) if low_text else 0
        high = (int(high_text) if high_text else None) if comma else low
        end = found.end()
    else:
        return None
    if end < len(pattern) and pattern[end] == '+':
        message = 'must not use a possessive repetition'
        raise UnsafePattern(message)
    if end < len(pattern) and pattern[end] == '?':
        end += 1
    return low, high, end


def _escape(pattern, index):
    """The index after the escape at ``index`` (``UnsafePattern`` for a backreference or an escape not understood)."""
    escaped = pattern[index + 1:index + 2]
    if escaped.isdigit() or (escaped.isalpha() and escaped not in _ESCAPES):
        message = f'must not use the escape \\{escaped}'
        raise UnsafePattern(message)
    return index + 2


def _class_end(pattern, index):
    """The index after the character class opened at ``index``."""
    index += 1
    if pattern[index:index + 1] == '^':
        index += 1
    if pattern[index:index + 1] == ']':
        index += 1
    while index < len(pattern) and pattern[index] != ']':
        index = _escape(pattern, index) if pattern[index] == '\\' else index + 1
    return index + 1


def _group_start(pattern, index):
    """The index after the opening of the group at ``index`` (``UnsafePattern`` for anything but a plain or named group)."""
    if pattern[index + 1:index + 2] != '?':
        return index + 1
    if pattern.startswith('(?:', index):
        return index + 3
    named = _NAMED_GROUP.match(pattern, index)
    if not named:
        raise UnsafePattern(_REFUSED_GROUP)
    return named.end()


def _over_budget():
    message = (
        f'is too open: its choices must stay under {MAX_BUDGET} over {MAX_TEXT} characters; bound the repeats '
        r'(\d{1,10} instead of \d+) or put the captured amount last'
    )
    return UnsafePattern(message)


class _Part:
    """One atom with its quantifier: a plain atom (``branches`` None) or a group (its branches, each a list of parts)."""

    def __init__(self, low, high, branches=None):
        self.low, self.high, self.branches = low, high, branches

    def cost(self, last):
        """The factor the part multiplies the budget by; ``last`` when nothing that can fail follows it, so the first way
        it matches ends the search and a variable repetition at the end of a pattern never backtracks."""
        group = self.branches is not None
        inner = sum(_cost(branch, last and self.low == self.high == 1) for branch in self.branches) if group else 1
        if self.low == self.high:
            return self.fixed(inner, group=group)
        if self.high == 1:
            return 1 if last else inner + 1
        if inner > 1:
            message = 'must not repeat a group that holds a choice (a variable repetition or an alternation)'
            raise UnsafePattern(message)
        return 1 if last else min(MAX_TEXT if self.high is None else self.high, MAX_TEXT) - self.low + 1

    def fixed(self, inner, *, group):
        """A group repeated a fixed number of times: its budget to that power, or the count when it holds no choice."""
        if not group or self.low < 2:
            return inner
        if inner < 2:
            return self.low
        result = 1
        for _ in range(self.low):
            result *= inner
            if result > MAX_BUDGET:
                raise _over_budget()
        return result


def _cost(parts, last):
    """The budget of a sequence of parts: the product of what each one multiplies it by."""
    budget = 1
    for position, part in enumerate(parts):
        failing_after = any(later.low for later in parts[position + 1:])
        budget *= part.cost(last and not failing_after)
        if budget > MAX_BUDGET:
            raise _over_budget()
    return budget


class _Parser:
    """Reads a pattern into parts, refusing whatever it does not understand."""

    def __init__(self, pattern):
        self.pattern = pattern
        self.index = 0

    def parse(self):
        branches = self.alternation(0)
        if self.index != len(self.pattern):
            message = 'is not understood'
            raise UnsafePattern(message)
        return branches

    def alternation(self, depth):
        if depth > MAX_DEPTH:
            message = f'must not nest groups more than {MAX_DEPTH} deep'
            raise UnsafePattern(message)
        branches = [self.sequence(depth)]
        while self.pattern[self.index:self.index + 1] == '|':
            self.index += 1
            branches.append(self.sequence(depth))
        return branches

    def sequence(self, depth):
        parts = []
        while self.index < len(self.pattern) and self.pattern[self.index] not in '|)':
            parts.append(self.part(depth))
        return parts

    def part(self, depth):
        branches = self.atom(depth)
        found = _quantifier(self.pattern, self.index)
        if not found:
            return _Part(1, 1, branches)
        low, high, self.index = found
        if low > MAX_REPEAT or (high is not None and high > MAX_REPEAT):
            message = f'must not repeat more than {MAX_REPEAT} times'
            raise UnsafePattern(message)
        return _Part(low, high, branches)

    def atom(self, depth):
        """The branches of the group at the cursor, or None for any other atom; the cursor moves past it."""
        char = self.pattern[self.index]
        if char == '\\':
            self.index = _escape(self.pattern, self.index)
        elif char == '[':
            self.index = _class_end(self.pattern, self.index)
        elif char == '(':
            self.index = _group_start(self.pattern, self.index)
            branches = self.alternation(depth + 1)
            if self.pattern[self.index:self.index + 1] != ')':
                message = 'is not understood'
                raise UnsafePattern(message)
            self.index += 1
            return branches
        elif char in '*+?':
            message = 'is not understood'
            raise UnsafePattern(message)
        else:
            self.index += 1
        return None


def _budget(pattern):
    """The budget of ``pattern`` (the sum over its top-level branches, as for a group); ``UnsafePattern`` at what it does
    not accept or when the budget is over ``MAX_BUDGET``."""
    budget = sum(_cost(branch, last=True) for branch in _Parser(pattern).parse())
    if budget > MAX_BUDGET:
        raise _over_budget()
    return budget


def check(pattern):
    """The reason ``pattern`` cannot be used as a rule pattern, or None when it can."""
    if len(pattern) > MAX_PATTERN:
        return f'must be at most {MAX_PATTERN} characters'
    try:
        re.compile(pattern)
    except re.error:
        return 'is not a valid regular expression'
    try:
        _budget(pattern)
    except UnsafePattern as error:
        return str(error)
    return None


def compile_safe(pattern, flags=0):
    """The compiled ``pattern``; ``UnsafePattern`` when ``check`` refuses it, so an unsafe pattern is never executed."""
    reason = check(pattern)
    if reason:
        raise UnsafePattern(reason)
    return re.compile(pattern, flags)


def search(compiled, text):
    """``compiled.search`` over the first ``MAX_TEXT`` characters of ``text``."""
    return compiled.search(text[:MAX_TEXT])

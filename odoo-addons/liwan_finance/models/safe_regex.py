# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""A bounded subset of Python regular expressions for the patterns tenants write into reconciliation rules.

The patterns run on text that comes from outside (a bank's payment reference), and Python's ``re`` backtracks, so one
nested or overlapping repetition can hold a worker for minutes. There is no linear-time engine here and no new dependency
is wanted, so a pattern is accepted only when its worst case is a low-degree polynomial of a short text:

* no backreference, lookaround, conditional, comment or inline flag (``(?:...)`` and ``(?P<name>...)`` only);
* a repeated group holds neither a variable repetition nor an alternation (``(a+)+`` and ``(a|a)*`` are the classic
  exponential cases), while a fixed repetition such as ``(\\d{3},)*`` is harmless;
* no repeat above ``MAX_REPEAT`` and at most ``MAX_WIDE`` wide repetitions (unbounded, or above ``WIDE_BOUND``), because
  that count is the degree of the polynomial: ``a*a*a*b`` over n characters costs about n^4;
* a pattern is searched in the first ``MAX_TEXT`` characters of a text only.

``check`` is the validation of a pattern written through the API and the guard before a stored one runs: it answers the
words that complete "the pattern ..." (None when the pattern is accepted), and a pattern that fails it is never compiled
or executed.
"""
import re

MAX_PATTERN = 255
MAX_TEXT = 128
MAX_REPEAT = 100
WIDE_BOUND = 20
MAX_WIDE = 3

_BRACES = re.compile(r'\{([0-9]*)(,([0-9]*))?\}')
_NAMED_GROUP = re.compile(r'\(\?P<[A-Za-z_][A-Za-z0-9_]*>')
_ESCAPES = frozenset('dDwWsSbBAZnrtfvxuU')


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


def _class_end(pattern, index):
    """The index after the character class opened at ``index``."""
    index += 1
    if pattern[index:index + 1] == '^':
        index += 1
    if pattern[index:index + 1] == ']':
        index += 1
    while index < len(pattern) and pattern[index] != ']':
        index += 2 if pattern[index] == '\\' else 1
    return index + 1


def _group_start(pattern, index):
    """The index after the opening of the group at ``index`` (``UnsafePattern`` for anything but a plain or named group)."""
    if pattern[index + 1:index + 2] != '?':
        return index + 1
    if pattern.startswith('(?:', index):
        return index + 3
    named = _NAMED_GROUP.match(pattern, index)
    if named:
        return named.end()
    message = 'must not use lookaround, backreferences, conditionals, comments or inline flags'
    raise UnsafePattern(message)


def _scan(pattern):
    """Walk ``pattern`` once; ``UnsafePattern`` at the first construct outside the subset."""
    frames = [{'variable': False, 'alternation': False}]
    last_group = None
    wide = 0
    index = 0
    while index < len(pattern):
        char = pattern[index]
        found = _quantifier(pattern, index)
        if found:
            low, high, index = found
            if low > MAX_REPEAT or (high is not None and high > MAX_REPEAT):
                raise UnsafePattern(f'must not repeat more than {MAX_REPEAT} times')
            repeated = high is None or high > 1
            variable = low != high
            if last_group and repeated and (last_group['variable'] or last_group['alternation']):
                message = 'must not repeat a group that holds a variable repetition or an alternation'
                raise UnsafePattern(message)
            if high is None or high > WIDE_BOUND:
                wide += 1
                if wide > MAX_WIDE:
                    raise UnsafePattern(f'must have at most {MAX_WIDE} wide repetitions (*, +, {{n,}} or a repeat above {WIDE_BOUND})')
            frames[-1]['variable'] |= variable
            last_group = None
            continue
        last_group = None
        if char == '\\':
            escaped = pattern[index + 1:index + 2]
            if escaped.isdigit() or (escaped.isalpha() and escaped not in _ESCAPES):
                raise UnsafePattern(f'must not use the escape \\{escaped}')
            index += 2
        elif char == '[':
            index = _class_end(pattern, index)
        elif char == '(':
            index = _group_start(pattern, index)
            frames.append({'variable': False, 'alternation': False})
        elif char == ')':
            last_group = frames.pop()
            frames[-1]['variable'] |= last_group['variable']
            frames[-1]['alternation'] |= last_group['alternation']
            index += 1
        else:
            if char == '|':
                frames[-1]['alternation'] = True
            index += 1


def check(pattern):
    """The reason ``pattern`` cannot be used as a rule pattern, or None when it can."""
    if len(pattern) > MAX_PATTERN:
        return f'must be at most {MAX_PATTERN} characters'
    try:
        re.compile(pattern)
    except re.error:
        return 'is not a valid regular expression'
    try:
        _scan(pattern)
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

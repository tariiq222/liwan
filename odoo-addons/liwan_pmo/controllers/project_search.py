# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Exact folded project suggestions through bounded, access-checked ORM pages."""
import re

_DIACRITICS = re.compile(r'[\u064b-\u0652\u0670\u0640]')
_VARIANTS = ('اآأإٱ', 'يىئ', 'هة', 'وؤ')
_FOLD = str.maketrans({letter: group[0] for group in _VARIANTS for letter in group[1:]})
_VARIANTS_BY_LETTER = {group[0]: group for group in _VARIANTS}
_CANDIDATE_CHARACTERS = 8
_SEARCH_BATCH = 200


def fold_project_name(value):
    """Match the web searchFold Arabic alphabet and optional marks, then lowercase."""
    return _DIACRITICS.sub('', value).translate(_FOLD).lower()


def project_name_candidate_domain(needle):
    """Necessary, never sufficient conditions; at most eight distinct characters.

    Marks can occur between any two characters, so even a Latin run cannot safely
    be sent as one ilike term. Per-character alternatives avoid exponential word
    variants; the exact folded substring is checked after reading each batch.
    """
    domain = []
    characters = dict.fromkeys(char for char in needle if not char.isspace())
    for char in list(characters)[:_CANDIDATE_CHARACTERS]:
        variants = _VARIANTS_BY_LETTER.get(char, char)
        domain.extend(['|'] * (len(variants) - 1))
        for variant in variants:
            literal = variant.replace('\\', '\\\\').replace('%', r'\%').replace('_', r'\_')
            domain.append(('name', 'ilike', literal))
    return domain


def search_project_options(Project, domain, q, limit, offset):
    """Return only id/name, stopping as soon as the requested matching page is full.

    The caller keeps its own user/company context and record rules. Offset counts
    exact matches, not broader candidates. No whole candidate recordset is loaded.
    """
    needle = fold_project_name(q)
    candidate_domain = domain + project_name_candidate_domain(needle)
    candidate_offset = 0
    matched = 0
    items = []
    while True:
        candidates = Project.search_fetch(
            candidate_domain, ['name'], order='name, id', limit=_SEARCH_BATCH, offset=candidate_offset,
        )
        for project in candidates:
            if needle not in fold_project_name(project.name):
                continue
            if matched >= offset:
                items.append({'id': project.id, 'name': project.name})
                if len(items) == limit:
                    return items
            matched += 1
        if len(candidates) < _SEARCH_BATCH:
            return items
        candidate_offset += len(candidates)

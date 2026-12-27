# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Exact folded project suggestions inside the caller's ORM query."""
from odoo.fields import Domain
from odoo.tools import SQL

# Same alphabet and marks as apps/web/app/utils/searchFold.ts. translate removes
# the trailing marks because they have no corresponding replacement character.
_FOLD_FROM = 'آأإٱىةؤئ' + ''.join(chr(code) for code in range(0x064B, 0x0653)) + '\u0670\u0640'
_FOLD_TO = 'اااايهوي'


def _fold_sql(value):
    return SQL('lower(translate(%s, %s, %s))', value, _FOLD_FROM, _FOLD_TO)


def project_name_domain(q):
    """Fold the active translated field and bound term with literal substring semantics.

    Odoo owns field resolution, table joins and record rules. This expression is
    combined with the caller's domain before normal database limit and offset.
    """
    def to_sql(model, alias, query):
        name = model._field_to_sql(alias, 'name', query)
        return SQL('strpos(%s, %s) > 0', _fold_sql(name), _fold_sql(q))

    return Domain.custom(to_sql=to_sql)


def search_project_options(Project, domain, q, limit, offset):
    projects = Project.search_fetch(
        Domain(domain) & project_name_domain(q), ['name'], order='name, id', limit=limit, offset=offset,
    )
    return [{'id': project.id, 'name': project.name} for project in projects]

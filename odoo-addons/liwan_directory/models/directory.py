# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanDirectory(models.AbstractModel):
    """The people picker: active internal users of the current company.

    Ids are ``res.users`` ids (the ``PersonRef`` contract), never HR employee
    ids. Every lookup runs in the caller's environment.
    """
    _name = 'liwan.directory'
    _description = 'LiwanOS people directory'
    _liwan_scope = 'global'

    @api.model
    def _liwan_directory_feature_keys(self):
        """Feature keys that open /api/v1/people, composed through super().

        Each application that picks people adds its own key; the route is
        open while any of them is readable.
        """
        return ()

    @api.model
    def _liwan_directory_has_base_consumer(self):
        return False

    @api.model
    def _liwan_people_domain(self):
        return [
            ('active', '=', True),
            ('share', '=', False),
            ('company_ids', 'in', [self.env.company.id]),
        ]

    @api.model
    def _liwan_search_people(self, query=None, limit=20, offset=0):
        """The people offered to choose from: never vendor support, which is not one of the customer's own people."""
        support = self.env['liwan.access.service']._liwan_vendor_support_users()
        domain = [*self._liwan_people_domain(), ('id', 'not in', support.ids)]
        if query:
            domain.append(('name', 'ilike', query))
        return self.env['res.users'].search(domain, order='name, id', limit=limit, offset=offset)

    @api.model
    def _liwan_people(self, user_ids):
        """The users among ``user_ids`` that a record may name. It checks ids a client sends, stored ones included, so it
        accepts vendor support, whom an existing record may already name although the search never offers them."""
        return self.env['res.users'].search([('id', 'in', list(user_ids)), *self._liwan_people_domain()])

# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""The readiness check of the setup agent (spec 2026-11-04 §6.13): what is still missing for the tenant, as the caller may see
it. It changes nothing; each item names the page that fixes it. liwan_ai knows no application: the record checks are declared
in the registry of liwan_api by each application. An unsigned AI acknowledgement is not listed: no run, and so no readiness
check, happens without a signed one."""
from odoo import api, models
from odoo.exceptions import AccessError

SEVERITIES = ('recommended', 'optional')
SETTINGS_PAGE = '/settings'
USERS_PAGE = '/settings/team/users'
USERS_READ = 'access.users.read'
LISTED_SETTINGS = 3


def item(key, severity, page, label_ar, label_en):
    return {'key': key, 'severity': severity, 'page': page, 'label': {'ar': label_ar, 'en': label_en}}


class LiwanAiReadiness(models.AbstractModel):
    _inherit = 'liwan.ai.readiness'

    @api.model
    def _liwan_ai_missing(self):
        """The items still missing for the tenant, as the caller may see them, most urgent first."""
        found = [
            *self._liwan_ai_user_items(),
            *self._liwan_ai_settings_items(),
            *self._liwan_ai_record_items(),
        ]
        return sorted(found, key=lambda entry: SEVERITIES.index(entry['severity']))

    @api.model
    def _liwan_ai_user_items(self):
        access = self.env['liwan.access.service']
        if not access._liwan_has_capability(self.env.user, USERS_READ):
            return []
        # Vendor support holds its access without a role and is no person of the tenant to give one to.
        assigned = self.env['liwan.access.assignment']._read_group([('company_id', '=', self.env.company.id)], ['user_id'])
        idle = self.env['res.users'].search_count([
            ('share', '=', False), ('company_ids', 'in', self.env.company.ids),
            ('id', 'not in', [*(user.id for [user] in assigned), *access._liwan_vendor_support_users().ids]),
        ])
        if not idle:
            return []
        return [item(
            'access.users_without_role', 'recommended', USERS_PAGE,
            f'{idle} من المستخدمين بلا أي دور في هذه الشركة، فلا يرون شيئًا حتى يُمنحوا دورًا',
            f'{idle} users have no role in this company, so they see nothing until given one',
        )]

    @api.model
    def _liwan_ai_settings_items(self):
        """One item per application whose settings the caller may change but nobody has saved yet."""
        unsaved = {}
        for setting in self.env['liwan.ai.setting.registry']._liwan_ai_manageable():
            if not self.env[setting['model']]._liwan_current():
                unsaved.setdefault(setting['owner'], []).append(setting)
        found = []
        for owner, settings in unsaved.items():
            listed = settings[:LISTED_SETTINGS]
            more = len(settings) > len(listed)
            found.append(item(
                f"settings.{owner.removeprefix('liwan_')}", 'recommended', SETTINGS_PAGE,
                'إعدادات لم تُحفظ بعد: ' + '، '.join(entry['label_ar'] for entry in listed) + ('…' if more else ''),
                'Settings not saved yet: ' + ', '.join(entry['label_en'] for entry in listed) + ('…' if more else ''),
            ))
        return found

    @api.model
    def _liwan_ai_record_items(self):
        """An enabled application the caller may read that holds no record yet; a cheap existence check in the caller's own access."""
        entitlement = self.env['liwan.entitlement.service']
        access = self.env['liwan.access.service']
        found = []
        for check in self._liwan_ai_check_map().values():
            if not entitlement._liwan_feature_read(check['feature_key']) or not access._liwan_has_capability(self.env.user, check['capability']):
                continue
            try:
                empty = not self.env[check['model']].search_count(list(check.get('domain', [])), limit=1)
            except AccessError:
                continue
            if empty:
                found.append(item(f"records.{check['key']}", 'optional', check['page'], check['label_ar'], check['label_en']))
        return found

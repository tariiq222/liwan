# Part of Odoo. See LICENSE file for full copyright and licensing details.
APPLICATION = 'inbox.enabled'
# Each new module key and the query that tells whether the database already uses the module.
MODULE_USE = {
    'inbox.tiktok': "SELECT EXISTS (SELECT 1 FROM liwan_inbox_channel WHERE kind = 'tiktok')",
    'inbox.team': '''
        SELECT EXISTS (SELECT 1 FROM liwan_inbox_department)
            OR EXISTS (SELECT 1 FROM liwan_inbox_agent WHERE NOT available)
            OR EXISTS (SELECT 1 FROM liwan_inbox_hours_range WHERE agent_id IS NOT NULL)
            OR EXISTS (
                SELECT 1 FROM liwan_inbox_settings
                 WHERE assignment_policy <> 'manual' OR agent_shifts_enabled OR unavailable_release <> 'keep'
            )
    ''',
}


def migrate(cr, version):
    """A module a tenant already uses follows the application; a stored value is never replaced."""
    if not version:
        return
    for key, use_query in MODULE_USE.items():
        cr.execute(use_query)
        params = {'application': APPLICATION, 'key': key, 'used': cr.fetchone()[0]}
        cr.execute(
            '''
            UPDATE liwan_tenant_profile
               SET features = features || jsonb_build_object(
                       %(key)s::text, %(used)s AND COALESCE(features -> %(application)s = 'true'::jsonb, false))
             WHERE features IS NOT NULL AND NOT features ? %(key)s
            ''',
            params,
        )
        cr.execute(
            '''
            UPDATE liwan_tenant_profile
               SET post_trial_features = post_trial_features || jsonb_build_object(
                       %(key)s::text, %(used)s AND COALESCE(post_trial_features -> %(application)s = 'true'::jsonb, false))
             WHERE post_trial_features IS NOT NULL AND NOT post_trial_features ? %(key)s
            ''',
            params,
        )
        cr.execute(
            '''
            UPDATE liwan_tenant_profile
               SET retained_read_features = retained_read_features || jsonb_build_array(%(key)s::text)
             WHERE %(used)s AND retained_read_features ? %(application)s AND NOT retained_read_features ? %(key)s
            ''',
            params,
        )

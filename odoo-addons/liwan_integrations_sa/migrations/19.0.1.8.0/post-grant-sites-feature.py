# Part of Odoo. See LICENSE file for full copyright and licensing details.
def migrate(cr, version):
    """The website connection follows the integrations in the three stored lists; a stored value is never replaced."""
    if not version:
        return
    params = {'application': 'integrations.enabled', 'key': 'integrations.sites'}
    cr.execute(
        '''
        UPDATE liwan_tenant_profile
           SET features = features || jsonb_build_object(
                   %(key)s::text, COALESCE(features -> %(application)s = 'true'::jsonb, false))
         WHERE features IS NOT NULL AND NOT features ? %(key)s
        ''',
        params,
    )
    cr.execute(
        '''
        UPDATE liwan_tenant_profile
           SET post_trial_features = post_trial_features || jsonb_build_object(
                   %(key)s::text, COALESCE(post_trial_features -> %(application)s = 'true'::jsonb, false))
         WHERE post_trial_features IS NOT NULL AND NOT post_trial_features ? %(key)s
        ''',
        params,
    )
    cr.execute(
        '''
        UPDATE liwan_tenant_profile
           SET retained_read_features = retained_read_features || jsonb_build_array(%(key)s::text)
         WHERE retained_read_features ? %(application)s AND NOT retained_read_features ? %(key)s
        ''',
        params,
    )

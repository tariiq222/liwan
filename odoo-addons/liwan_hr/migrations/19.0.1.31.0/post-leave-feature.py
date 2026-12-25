# Part of Odoo. See LICENSE file for full copyright and licensing details.
APPLICATION = 'hr.enabled'
LEAVE = 'hr.leave'


def migrate(cr, version):
    """Leave becomes a module: a tenant keeps it exactly where it holds HR, now, after its trial and in retained reads.

    The value replaces a stored one: a registry load before this script closes every key the policy lacks.
    """
    if not version:
        return
    cr.execute(
        '''
        UPDATE liwan_tenant_profile
           SET features = CASE WHEN jsonb_exists(features, %(application)s)
                               THEN features || jsonb_build_object(%(leave)s::text, features -> %(application)s)
                               ELSE features END,
               post_trial_features = CASE WHEN jsonb_exists(post_trial_features, %(application)s)
                                          THEN post_trial_features || jsonb_build_object(%(leave)s::text, post_trial_features -> %(application)s)
                                          ELSE post_trial_features END,
               retained_read_features = CASE WHEN jsonb_exists(retained_read_features, %(application)s)
                                                  AND NOT jsonb_exists(retained_read_features, %(leave)s)
                                             THEN retained_read_features || jsonb_build_array(%(leave)s::text)
                                             ELSE retained_read_features END
        ''',
        {'application': APPLICATION, 'leave': LEAVE},
    )

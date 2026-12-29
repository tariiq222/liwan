# Part of Odoo. See LICENSE file for full copyright and licensing details.
def migrate(cr, version):
    """Validate original policies before the frozen 31.0 post script can overwrite the leave key.

    A live module requires its parent live. A retained module requires its parent readable in each present policy,
    including the fallback after a trial: retained reads are global, not confined to the current policy.
    """
    if not version:
        return
    cr.execute(
        """
        SELECT profile.id, policy.name, module.key, module.parent
          FROM liwan_tenant_profile profile
          CROSS JOIN LATERAL (VALUES ('features', profile.features),
                                     ('post_trial_features', profile.post_trial_features)) policy(name, features)
          CROSS JOIN (VALUES ('hr.leave', 'hr.enabled'), ('hr.custody', 'hr.expenses')) module(key, parent)
         WHERE policy.features IS NOT NULL
           AND ((policy.features -> module.key = 'true'::jsonb
                 AND policy.features -> module.parent IS DISTINCT FROM 'true'::jsonb)
                OR (COALESCE(profile.retained_read_features, '[]'::jsonb) ? module.key
                    AND NOT (COALESCE(policy.features -> module.parent = 'true'::jsonb, false)
                             OR COALESCE(profile.retained_read_features, '[]'::jsonb) ? module.parent)))
         ORDER BY profile.id, policy.name, module.key
        """,
    )
    invalid = cr.fetchone()
    if invalid:
        row_id, policy, key, parent = invalid
        raise ValueError(
            f'liwan_hr: cannot merge modules: liwan_tenant_profile id={row_id}, policy={policy}, '
            f'{key} needs {parent} enabled for writes or readable for retained reads. '
            'Run the read check in docs/migrations.md and repair the policy before upgrading.',
        )

# Part of Odoo. See LICENSE file for full copyright and licensing details.
def migrate(cr, version):
    """Leave joins the HR base; custody joins expenses. Run after the frozen 31.0 post migration, before registry hooks.

    The pre migration validated every original row before any mutation. Digests identify the policy received from its
    source and stay intact; this local schema migration does not replace that source revision.
    """
    if not version:
        return
    cr.execute(
        """
        UPDATE liwan_tenant_profile
           SET features = features - 'hr.leave' - 'hr.custody',
               post_trial_features = post_trial_features - 'hr.leave' - 'hr.custody',
               retained_read_features = retained_read_features - 'hr.leave' - 'hr.custody'
        """,
    )

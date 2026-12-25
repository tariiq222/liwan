# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Notify',
    'summary': 'liwan platform: the shared notification bell — delivery, type registry, /api/v1/notifications',
    'version': '19.0.1.5.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # Shared service (spec 2.1, layer 2): it knows no application. Each
    # application registers its notification kinds in liwan.notify.registry.
    # liwan_api: api_handler, the registry-driven feature gate and LiwanApiCase.
    # mail: a bell row is a mail.message plus an inbox mail.notification.
    # digest, auth_signup, mail_bot: stock modules whose periodic mail and OdooBot sender the cleanup removes;
    # depending on them guarantees they are loaded (and mail_bot has set base.partner_root) before the install
    # hook and the migration run.
    'depends': ['liwan_api', 'mail', 'digest', 'auth_signup', 'mail_bot'],
    'data': [
        'security/mail_domain_groups.xml',
        'security/ir.model.access.csv',
        'security/message_template_rules.xml',
        'data/mail_domain_permissions.xml',
        'data/mail_crons.xml',
    ],
    'post_init_hook': 'post_init_hook',
    'installable': True,
    'application': False,
}

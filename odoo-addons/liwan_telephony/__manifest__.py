# Part of Odoo. See LICENSE file for full copyright and licensing details.
{
    'name': 'liwan Telephony',
    'summary': 'liwan platform: the Telephony application — calls, extensions, lines and the machine event route',
    'version': '19.0.1.16.0',
    'category': 'Hidden',
    'author': 'Tariq Alwalidi',
    'license': 'LGPL-3',
    # liwan_api: shared api_handler/ApiError + LiwanApiCase. An application depends on liwan_api and no other
    # application (spec R3); it owns its capabilities, groups, role and record rules (spec R2).
    # liwan_customers: the shared customer service, whose link and gate decide whether a call names its customer
    # (R4: a shared service is above no application, so an application reaches it from inside its own addon).
    # phone_validation: the one phone normaliser; calls and line numbers are stored in E.164 with it.
    'depends': ['liwan_api', 'liwan_customers', 'liwan_notify', 'phone_validation'],
    'data': [
        'security/telephony_capability_groups.xml',
        'security/ir.model.access.csv',
        'security/telephony_rules.xml',
        'data/telephony_routing_fence.xml',
        'data/telephony_settings.xml',
        'data/telephony_access_permissions.xml',
        'data/telephony_roles.xml',
        'data/telephony_events_user.xml',
        'data/telephony_cron.xml',
    ],
    # Recording is off on the pbx before the addon's policy and sweep go: an uninstalled addon cannot stop a channel.
    'uninstall_hook': 'uninstall_hook',
    'installable': True,
    'application': False,
}

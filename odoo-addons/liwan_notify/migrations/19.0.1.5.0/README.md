`liwan_notify` 19.0.1.5.0 adds the `liwan.message.template` table, its company-isolation record rule (`liwan_message_template_company_rule`), and the `mail.templates.manage` capability (`group_cap_mail_templates_manage` and `permission_mail_templates_manage`).

No existing rows migrate. On both fresh install and upgrade, `<function model="liwan.access.service" name="_liwan_repair_builtin_role_grants"/>` in `data/mail_domain_permissions.xml` links `mail.templates.manage` to `liwan_core.role_system_admin`.

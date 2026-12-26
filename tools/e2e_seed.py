# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Seed the e2e scratch database through Odoo (never through the Nuxt UI).

Run by tools/e2e_isolated.mjs after the first install of ``liwan_scratch_e2e``:

    odoo-bin shell -c <scratch conf> -d liwan_scratch_e2e --no-http < tools/e2e_seed.py

Idempotent: it opens the legacy full-product policy once, creates or resets the
two technical test accounts, and builds the demo company used by the persona
journeys: departments, two branches, custom roles, persona users with LiwanOS
roles, and one linked employee per persona with its manager chain. Business records (projects, leave, invoices,
requests) are left to the tests, which create them through the UI.

Every password below is a test-only credential for the disposable scratch
database; the defaults are mirrored in e2e.config.ts and can be overridden with E2E_USER_<KEY>_PASSWORD.
"""
import json
import os

DB_GUARD = 'liwan_scratch_e2e'
COMPANY_NAME = 'شركة نخبة الأعمال للتقنية'
EMAIL_DOMAIN = 'nukhba.example.test'
ACCOUNTS = (
    # login, display name, groups, password env var, default password
    ('e2e_admin', 'E2E Admin', ('base.group_user', 'base.group_system', 'liwan_core.group_employee', 'liwan_pmo.group_pmo_manager',
      'liwan_hr.group_hr_manager', 'liwan_core.group_access_admin'),
     'E2E_USER_ADMIN_PASSWORD', 'liwan-e2e-admin-2026'),
    ('e2e_employee', 'E2E Employee', ('base.group_user', 'liwan_core.group_employee'),
     'E2E_USER_EMPLOYEE_PASSWORD', 'liwan-e2e-employee-2026'),
)
# department -> persona key of its head
DEPARTMENT_HEADS = {
    'الإدارة العامة': 'ceo', 'الموارد البشرية': 'hr_manager', 'المالية': 'cfo',
    'تقنية المعلومات': 'it_admin', 'المشاريع': 'pm', 'العمليات': 'ops_manager', 'المبيعات': 'crm_manager',
}
PERSONAS = (
    # key, display name, job title, department, manager key, role keys
    ('ceo', 'خالد العتيبي', 'المدير العام', 'الإدارة العامة', None, ('employee', 'pmo_manager', 'operations_reviewer')),
    ('it_admin', 'فهد الشمري', 'مسؤول النظام', 'تقنية المعلومات', 'ceo', ('employee', 'system_admin')),
    ('hr_manager', 'نورة القحطاني', 'مديرة الموارد البشرية', 'الموارد البشرية', 'ceo',
     ('employee', 'hr_manager', 'documents_manager', 'operations_reviewer')),
    ('payroll', 'ريم الدوسري', 'أخصائية الرواتب', 'الموارد البشرية', 'hr_manager', ('employee', 'payroll_manager')),
    ('cfo', 'عبدالله الحربي', 'المدير المالي', 'المالية', 'ceo', ('employee', 'finance_manager')),
    ('accountant', 'سلمان الزهراني', 'محاسب', 'المالية', 'cfo', ('employee', 'finance_accountant')),
    ('auditor', 'هند المطيري', 'مدققة مالية', 'المالية', 'cfo', ('employee', 'finance_auditor')),
    ('pm', 'ماجد الغامدي', 'مدير مشاريع', 'المشاريع', 'ceo', ('employee', 'operations_reviewer')),
    ('ops_manager', 'لمى السبيعي', 'مديرة العمليات', 'العمليات', 'ceo', ('employee', 'operations_manager')),
    ('staff1', 'يوسف المالكي', 'مطور برمجيات', 'تقنية المعلومات', 'pm', ('employee',)),
    ('staff2', 'سارة العمري', 'منسقة عمليات', 'العمليات', 'ops_manager', ('employee',)),
    ('crm_manager', 'أحمد السهلي', 'مدير المبيعات', 'المبيعات', 'ceo', ('employee', 'crm_manager')),
    ('crm_agent', 'مها الثبيتي', 'موظفة مبيعات', 'المبيعات', 'crm_manager', ('employee', 'crm_agent')),
    ('crm_agent2', 'نايف العسيري', 'موظف مبيعات', 'المبيعات', 'crm_manager', ('employee', 'crm_agent')),
)
# Personas whose only purpose is a custom role or a role combination no business persona holds.
ROLE_PERSONAS = (
    ('users_reader', 'رامي القرني', 'منسق الحسابات', 'تقنية المعلومات', 'it_admin', ('employee', 'e2e_users_reader')),
    ('ops_monitor', 'دانة الزهراني', 'مراقبة الطلبات', 'العمليات', 'ops_manager', ('employee', 'e2e_ops_monitor')),
    ('docs_editor', 'تركي البقمي', 'محرر مستندات', 'الموارد البشرية', 'hr_manager', ('employee', 'e2e_docs_editor')),
    ('fin_reader', 'أمل الجهني', 'متابعة المدفوعات', 'المالية', 'cfo', ('employee', 'e2e_payments_reader')),
    ('no_ai', 'بدر الرشيدي', 'موظف', 'العمليات', 'ops_manager', ('e2e_employee_no_ai',)),
    ('payroll_finance', 'جواهر العنزي', 'محاسبة رواتب', 'المالية', 'cfo', ('employee', 'payroll_manager', 'finance_manager')),
    ('no_roles', 'سعد الحربي', 'متدرب', 'تقنية المعلومات', 'it_admin', ()),
)
# Custom roles of the root company: key -> (Arabic name, capability keys; dependencies are added).
# `e2e_employee_no_ai` copies the built-in employee role without `ai.use`.
CUSTOM_ROLES = {
    'e2e_users_reader': ('قراءة المستخدمين فقط', ('access.users.read',)),
    'e2e_ops_monitor': ('متابعة العمليات فقط', ('operations.monitoring.read',)),
    'e2e_docs_editor': ('تحرير المستندات بلا إدارة الوصول', ('documents.items.manage',)),
    'e2e_payments_reader': ('قراءة المدفوعات فقط', ('finance.payments.read',)),
    'e2e_employee_no_ai': ('موظف بلا مساعد ذكي', None),
    'e2e_tasks_only': ('مهام شخصية فقط', ('tasks.tasks.read', 'tasks.tasks.create', 'tasks.tasks.write')),
}
# The Customer Messages application: without these three no seeded account holds any inbox.* capability, so every
# inbox scenario and its API routes were unreachable (finding 2026-11-07). Seeded after every other persona: see
# mobile_of() below.
INBOX_PERSONAS = (
    ('inbox_manager', 'منال الشريف', 'مديرة صندوق العملاء', 'المبيعات', 'ceo', ('employee', 'inbox_manager')),
    ('inbox_supervisor', 'راكان الدوسري', 'مشرف صندوق العملاء', 'المبيعات', 'inbox_manager', ('employee', 'inbox_supervisor')),
    ('inbox_agent', 'لمياء العتيبي', 'موظفة صندوق العملاء', 'المبيعات', 'inbox_supervisor', ('employee', 'inbox_agent')),
)
# The personal-tasks capabilities with no project right: every other persona that holds tasks.* also holds
# pmo.projects.read, so the convert refusal (TSK-94) had nobody to run it. Seeded last for the same reason as above.
TASKS_PERSONAS = (
    ('tasks_only', 'هيفاء الشهراني', 'منسقة مهام', 'العمليات', 'ops_manager', ('e2e_tasks_only',)),
)
# Holds the capabilities of both the Customer Messages and the CRM application (the conversation-to-opportunity rows
# CRM-140 and CRM-141): no other persona reaches both. Seeded last, like the tasks persona.
BRIDGE_PERSONAS = (
    ('inbox_crm_agent', 'سلمى المطيري', 'موظفة مبيعات ورسائل', 'المبيعات', 'crm_manager', ('employee', 'inbox_agent', 'crm_agent')),
    # Manages channels and CRM settings (CRM-150, CRM-151); `inbox_manager` holds the channel right alone (CRM-152).
    ('inbox_crm_admin', 'عبدالله القحطاني', 'مدير رسائل ومبيعات', 'المبيعات', 'crm_manager', ('employee', 'inbox_manager', 'crm_manager')),
)
# Books and pays expense claims and issues custody (the hr-expenses journey); seeded after the Customer Messages and CRM personas.
EXPENSE_PERSONAS = (
    ('expense_officer', 'هدى الشمراني', 'مسؤولة المصروفات', 'المالية', 'cfo', ('employee', 'expense_officer')),
)
# Manages the purchase settings of every company (the purchase journey adds it to the branches); seeded last.
PURCHASE_PERSONAS = (
    ('purchase_lead', 'طلال الشهراني', 'مدير المشتريات', 'المالية', 'cfo', ('employee', 'purchase_manager')),
)
# Personas whose login is their email address: the membership routes add an account to a branch by its email only.
EMAIL_LOGINS = ('purchase_lead',)
# Branches (child companies of the root) and the people who work only there.
BRANCHES = ('فرع جدة', 'فرع الدمام')
BRANCH_PERSONAS = (
    # key, display name, job title, branch, role keys
    ('jeddah_staff', 'وليد الحارثي', 'موظف مبيعات', 'فرع جدة', ('employee',)),
    ('dammam_manager', 'منيرة الشهري', 'مديرة فرع الدمام', 'فرع الدمام',
     ('employee', 'hr_manager', 'documents_manager', 'operations_manager', 'finance_manager')),
)

if env.cr.dbname != DB_GUARD:  # noqa: F821
    raise SystemExit(f'e2e_seed refuses database {env.cr.dbname!r}; only {DB_GUARD} is allowed')  # noqa: F821

# Every application of the release is installed; open the full legacy policy
# (pmo.enabled and the rest) once. A configured tenant is never rewritten.
registry = env['liwan.feature.registry']  # noqa: F821
env['liwan.tenant.profile']._liwan_initialize_legacy_policy(registry._liwan_installed_module_ids())  # noqa: F821

users = env['res.users'].with_context(no_reset_password=True)  # noqa: F821
# The API refuses an account without a mobile number, so every seeded login holds one (E.164, unique per login).
# Numbers follow the order logins are first seen, and a re-seed of an existing scratch database keeps its
# accounts' numbers, so a new persona is seeded after all existing ones: inserting it earlier would hand it a
# number an existing account still holds, which the unique mobile index rejects.
mobiles = {}


def mobile_of(login):
    return mobiles.setdefault(login, f'+9665000{len(mobiles) + 1:05d}')


# The stock `admin` login the real-Odoo specs sign in with is not one of the accounts below; it keeps a fixed number.
env.ref('base.user_admin').write({'liwan_mobile': '+966500000000', 'liwan_mobile_verified_at': env.cr.now()})  # noqa: F821


for login, name, groups, password_var, default_password in ACCOUNTS:
    password = os.environ.get(password_var) or default_password
    group_ids = [env.ref(xmlid).id for xmlid in groups]  # noqa: F821
    user = users.search([('login', '=', login)], limit=1)
    values = {'name': name, 'email': f'{login}@example.test', 'group_ids': [(6, 0, group_ids)], 'password': password,
              'liwan_mobile': mobile_of(login), 'liwan_mobile_verified_at': env.cr.now()}  # noqa: F821
    if user:
        user.write(values)
    else:
        users.create({**values, 'login': login})

company = env['liwan.tenant.profile'].search([], limit=1).root_company_id  # noqa: F821
company.write({'name': COMPANY_NAME})
Role = env['liwan.access.role']  # noqa: F821
Permission = env['liwan.access.permission']  # noqa: F821


def with_dependencies(permissions):
    closure = permissions
    while missing := closure.dependency_ids - closure:
        closure |= missing
    return closure


for key, (name_ar, capability_keys) in CUSTOM_ROLES.items():
    if capability_keys is None:
        permissions = Role.search([('key', '=', 'employee')]).permission_ids.filtered(lambda p: p.key != 'ai.use')
    else:
        permissions = with_dependencies(Permission.search([('key', 'in', capability_keys)]))
    values = {'name_ar': name_ar, 'permission_ids': [(6, 0, permissions.ids)]}
    role = Role.with_context(active_test=False).search([('key', '=', key)], limit=1)
    if role:
        role.write(values)
    else:
        Role.create({**values, 'key': key, 'type': 'custom', 'company_id': company.id})

branches = {}
for name in BRANCHES:
    branch = env['res.company'].search([('name', '=', name), ('parent_id', '=', company.id)], limit=1)  # noqa: F821
    branches[name] = branch or env['res.company'].create({'name': name, 'parent_id': company.id})  # noqa: F821

departments = {}
for name in DEPARTMENT_HEADS:
    department = env['hr.department'].search([('name', '=', name), ('company_id', '=', company.id)], limit=1)  # noqa: F821
    departments[name] = department or env['hr.department'].create({'name': name, 'company_id': company.id})  # noqa: F821

roles = {role.key: role for role in Role.search([('company_id', 'in', (False, company.id))])}
employees = {}


def login_of(key):
    return f'{key}@{EMAIL_DOMAIN}' if key in EMAIL_LOGINS else f'e2e_{key}'


def ensure_persona(key, name, job_title, home, role_keys, department=False, manager=False):
    """The login of KEY working in HOME only, holding ROLE_KEYS there, with one linked employee."""
    login = login_of(key)
    password = os.environ.get(f'E2E_USER_{key.upper()}_PASSWORD') or f'liwan-e2e-{key}-2026'
    values = {
        'name': name, 'email': f'{key}@{EMAIL_DOMAIN}', 'password': password, 'liwan_mobile': mobile_of(login),
        'liwan_mobile_verified_at': env.cr.now(),  # noqa: F821
        'company_id': home.id, 'company_ids': [(6, 0, home.ids)],
        'group_ids': [(6, 0, env.ref('base.group_user').ids)],  # noqa: F821
    }
    user = users.search([('login', '=', login)], limit=1)
    if user:
        user.write(values)
    else:
        user = users.create({**values, 'login': login})
    wanted = Role.browse([roles[role_key].id for role_key in role_keys])
    assignments = env['liwan.access.assignment'].search([('user_id', '=', user.id)])  # noqa: F821
    (assignments - assignments.filtered(lambda a: a.role_id in wanted and a.company_id == home)).unlink()
    for role in wanted - assignments.filtered(lambda a: a.company_id == home).role_id:
        env['liwan.access.assignment'].create({'user_id': user.id, 'role_id': role.id, 'company_id': home.id})  # noqa: F821
    user._liwan_sync_capability_groups()

    employee = env['hr.employee'].with_context(active_test=False).search([('user_id', '=', user.id)], limit=1)  # noqa: F821
    employee_values = {
        'name': name, 'job_title': job_title, 'work_email': f'{key}@{EMAIL_DOMAIN}',
        'department_id': department.id if department else False, 'company_id': home.id, 'active': True,
        'parent_id': manager.id if manager else False,
    }
    if employee:
        employee.write(employee_values)
    else:
        employee = env['hr.employee'].create({**employee_values, 'user_id': user.id})  # noqa: F821
    employees[key] = employee


for key, name, job_title, department_name, manager_key, role_keys in PERSONAS + ROLE_PERSONAS:
    ensure_persona(key, name, job_title, company, role_keys, departments[department_name], employees.get(manager_key, False))
for key, name, job_title, branch_name, role_keys in BRANCH_PERSONAS:
    ensure_persona(key, name, job_title, branches[branch_name], role_keys)
for key, name, job_title, department_name, manager_key, role_keys in INBOX_PERSONAS + TASKS_PERSONAS + BRIDGE_PERSONAS + EXPENSE_PERSONAS + PURCHASE_PERSONAS:
    ensure_persona(key, name, job_title, company, role_keys, departments[department_name], employees.get(manager_key, False))

for department_name, head_key in DEPARTMENT_HEADS.items():
    departments[department_name].manager_id = employees[head_key]

# The expense policy of the hr-expenses journey: manager approval, no receipts, custody on, and the three accounts a booking
# needs. Settings the finance bridge adds exist only while it is installed.
expense_settings = env['liwan.hr.expense.settings'].search([('company_id', '=', company.id)])  # noqa: F821
expense_accounts = env['account.account'].search([('company_ids', 'in', company.ids)])  # noqa: F821
expense_values = {'claim_approval': 'manager', 'receipt_required': 'off', 'custody': 'on'}
if 'journal_id' in expense_settings._fields:
    expense_values.update({
        'journal_id': env['account.journal'].search([('company_id', '=', company.id), ('type', '=', 'general')], limit=1).id,  # noqa: F821
        'employee_payable_account_id': expense_accounts.filtered(lambda a: a.account_type == 'liability_payable')[:1].id,
        'custody_account_id': expense_accounts.filtered(lambda a: a.account_type == 'asset_receivable')[:1].id,
    })
    env['liwan.hr.expense.category'].search([('company_id', '=', company.id)]).write(  # noqa: F821
        {'account_id': expense_accounts.filtered(lambda a: a.account_type == 'expense')[:1].id})
expense_settings.write(expense_values)

# A WhatsApp channel with two conversations for the bridge rows CRM-140 and CRM-141. The Meta ids are made-up test
# values and the connection holds no secrets (the scratch stack has no secret storage key): nothing here reaches Meta. The first contact has a fresh phone; the second one's phone is
# already held by an opportunity, so creating one from that conversation answers the duplicate-phone refusal.
BRIDGE_CHANNEL_NAME = 'واتساب الاختبار'
BRIDGE_CONTACTS = (
    ('سارة الحربي', '+966500200001', 'مرحبا، أرغب في عرض سعر'),
    ('ماجد الفهد', '+966500200002', 'هل لديكم موعد هذا الأسبوع؟'),
)
bridge_agent = env['res.users'].search([('login', '=', 'e2e_inbox_crm_agent')])  # noqa: F821
connection_model = env['liwan.integration.connection']  # noqa: F821
connection = connection_model.search([('company_id', '=', company.id), ('provider', '=', 'meta'), ('external_id', '=', '200000000099')])
if not connection:
    connection = connection_model.create({'company_id': company.id, 'provider': 'meta', 'external_id': '200000000099', 'state': 'connected'})
channel = env['liwan.inbox.channel'].search([('owner_company_id', '=', company.id), ('name', '=', BRIDGE_CHANNEL_NAME)], limit=1)  # noqa: F821
if not channel:
    channel = env['liwan.inbox.channel'].create({  # noqa: F821
        'name': BRIDGE_CHANNEL_NAME, 'owner_company_id': company.id, 'kind': 'whatsapp', 'state': 'connected',
        'phone_number_id': '100000000099', 'connection_id': connection.id,
    })
for name, phone, text in BRIDGE_CONTACTS:
    if env['liwan.inbox.contact'].search_count([('company_id', '=', company.id), ('phone', '=', phone)]):  # noqa: F821
        continue
    contact = env['liwan.inbox.contact'].create({'name': name, 'phone': phone, 'company_id': company.id})  # noqa: F821
    identity = env['liwan.inbox.contact.identity'].create({  # noqa: F821
        'contact_id': contact.id, 'channel_kind': 'whatsapp', 'address': phone.lstrip('+'), 'company_id': company.id,
    })
    conversation = env['liwan.inbox.conversation'].create({  # noqa: F821
        'channel_id': channel.id, 'contact_id': contact.id, 'identity_id': identity.id, 'company_id': company.id,
    })
    env['liwan.inbox.message'].create({  # noqa: F821
        'conversation_id': conversation.id, 'company_id': company.id, 'direction': 'in', 'body': text, 'delivery_state': 'received',
    })
duplicate_phone = BRIDGE_CONTACTS[1][1]
if not env['crm.lead'].with_context(active_test=False).search_count([('company_id', '=', company.id), ('phone', '=', duplicate_phone)]):  # noqa: F821
    env['crm.lead'].create({  # noqa: F821
        'name': 'فرصة ماجد الفهد', 'contact_name': BRIDGE_CONTACTS[1][0], 'phone': duplicate_phone, 'type': 'opportunity',
        'stage_id': env['crm.lead']._liwan_first_stage().id, 'company_id': company.id, 'user_id': bridge_agent.id,  # noqa: F821
    })

# The self-service journeys sign in as `e2e_employee`, which needs an employee file of its own.
self_service_user = env['res.users'].search([('login', '=', 'e2e_employee')])  # noqa: F821
if not env['hr.employee'].with_context(active_test=False).search_count([('user_id', '=', self_service_user.id)]):  # noqa: F821
    env['hr.employee'].create({'name': self_service_user.name, 'user_id': self_service_user.id, 'company_id': company.id})  # noqa: F821

# Sign-in is two-step and the scratch stack has no mail or SMS, so the code cannot be read. Each login gets a
# remembered device issued through the product's own model (what a successful second step would do); the raw tokens
# go to the git-ignored file E2E_DEVICE_FILE names, which the persona setup loads as the `liwan_device` cookie.
device_file = os.environ.get('E2E_DEVICE_FILE')
if device_file:
    devices = {}
    for login in [account[0] for account in ACCOUNTS] + [login_of(key) for key in employees]:
        device_user = users.search([('login', '=', login)], limit=1)
        devices[login] = env['liwan.login.device']._liwan_issue(device_user, 'e2e scratch')[1]  # noqa: F821
    os.makedirs(os.path.dirname(device_file), exist_ok=True)
    descriptor = os.open(device_file, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(descriptor, 'w') as handle:
        json.dump(devices, handle)

env.cr.commit()  # noqa: F821
print('e2e seed done:', [account[0] for account in ACCOUNTS], [login_of(key) for key in employees])  # noqa: T201

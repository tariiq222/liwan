# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Seed the golden Saudi Arabic demo template database across all 17 shipped applications.

Piped into ``odoo shell`` during golden demo template construction::

    odoo-bin shell -c /etc/odoo/odoo.conf -d <demo_template_db> --no-http < deploy/demo/seed_demo.py

This module also exposes pure constants and helpers (``DEMO_FEATURES``, ``DEMO_USERS``,
``SEED_MARKER``, ``validate_iban``, ``resolve_demo_features``, ``build_profile_policy_vals``)
without importing Odoo at module load time, so static and unit tests run without an Odoo runtime.
"""
from __future__ import annotations

import base64
import io
import os
import re
import secrets
import sys
import traceback
import wave
from datetime import date, datetime, time, timedelta

SEED_MARKER = 'LIWAN_DEMO_SEED:ok'

COMPANY_NAME = 'شركة الروابي للحلول التقنية'
BRANCH_NAME = 'فرع جدة — شركة الروابي'
BRANCH_UID = 'demo-branch-jeddah'
EMAIL_DOMAIN = 'alrawabi.demo.liwanos.com'
COMPANY_VAT = '310123456700003'
COMPANY_CR = '1010458921'
DEMO_TIMEZONE = 'Asia/Riyadh'
# Asia/Riyadh is fixed UTC+3 (no DST).
RIYADH_UTC_OFFSET_HOURS = 3

FORBIDDEN_DATABASES = frozenset({'liwan_dev', 'odoo19', 'postgres', 'template0', 'template1'})
# The one database the template build seeds (``deploy/release/demo_template.py``): the build name of the golden template.
DEMO_BUILD_DATABASE_RE = re.compile(r'liwan_demo_template_[0-9a-f]{16}_[0-9a-f]{16}_build')
# A local run on a disposable developer database: the operator names that one database in this variable, and it must
# be a ``liwan_scratch_demo*`` name. The production tenant database prefix is ``liwan_scratch_<32 hex>``, which this
# pattern never matches, so no tenant database can be seeded this way.
LOCAL_DATABASE_ENV = 'LIWAN_DEMO_SEED_LOCAL_DATABASE'
LOCAL_DATABASE_RE = re.compile(r'liwan_scratch_demo(?:_[a-z0-9_]{1,30})?')

SAUDI_IBAN_RE = re.compile(r'SA\d{22}')
SAUDI_MOBILE_RE = re.compile(r'\+9665\d{8}')
SAUDI_VAT_RE = re.compile(r'3\d{13}3')

FORBIDDEN_PARAM_KEYS = (
    'web.base.url.freeze',
    'liwan.control.tenant_id',
    'liwan.telephony.agent_url',
    'liwan.telephony.events_key_root',
    'liwan.telephony.reverse_key',
)

# The four outward applications are shown read-only (D15): these keys are off in the policy and retained for reads, so
# their read routes answer and every write route answers 403 `feature_not_included`.
DEMO_READ_ONLY_KEYS = (
    'inbox.enabled',
    'inbox.whatsapp',
    'inbox.tiktok',
    'inbox.team',
    'inbox.automation',
    'inbox.flows',
    'inbox.reports',
    'inbox.catalog',
    'inbox.campaigns',
    'telephony.enabled',
    'telephony.recording',
    'telephony.queues',
    'telephony.ivr',
    'telephony.monitoring',
    'payments.enabled',
    'payments.buy_links',
    'integrations.enabled',
    'integrations.sites',
)

DEMO_AI_CAPS = {
    'ai.messages.monthly': 5,
    'ai.assist.monthly': 5,
    'ai.balance.granted': 50000,
    'ai.allowance.trial': 0,
    'ai.allowance.monthly': 0,
    'ai.tool_calls.per_run': 5,
    'ai.output_tokens.per_run': 1024,
    'ai.tokens.monthly': 0,
    'ai.knowledge': False,
}

DEMO_AI_SETTINGS = {
    'provider_mode': 'platform',
    'messages_per_user_monthly': 0,
    'input_tokens_per_run': 32000,
    'monthly_spend_ceiling': 50000,
    'external_send': 'draft_only',
    'knowledge_enabled': False,
}

DEMO_FEATURES = {
    # Platform limits (headroom for sample records; account administration is unavailable to visitors).
    'users.limit': 25,
    'branches.extra_limit': 5,
    'storage.limit_mb': 2048,
    # All shipped interactive applications enabled.
    'pmo.enabled': True,
    'pmo.change_control': True,
    'pmo.baselines': True,
    'pmo.evm': True,
    'projects.max_projects': 100,
    'tasks.enabled': True,
    'hr.enabled': True,
    'hr.recruitment': True,
    'hr.shifts': True,
    'hr.onboarding': True,
    'hr.offboarding': True,
    'hr.assets': True,
    'hr.warnings': True,
    'hr.insurance': True,
    'hr.payroll': True,
    'hr.expenses': True,
    'crm.enabled': True,
    'crm.import': True,
    'crm.export': True,
    'sales.enabled': True,
    'finance.enabled': True,
    'purchase.enabled': True,
    'inventory.enabled': True,
    'helpdesk.enabled': True,
    'helpdesk.merge': True,
    'helpdesk.reports': True,
    'helpdesk.portal': True,
    'helpdesk.auto_close': True,
    'meetings.enabled': True,
    'appointments.enabled': True,
    'chat.enabled': True,
    # The outward applications are read-only (DEMO_READ_ONLY_KEYS); the two counted limits are the seeded rows.
    'inbox.enabled': False,
    'inbox.whatsapp': False,
    'inbox.tiktok': False,
    'inbox.team': False,
    'inbox.automation': False,
    'inbox.flows': False,
    'inbox.reports': False,
    'inbox.catalog': False,
    'inbox.campaigns': False,
    'inbox.channels': 1,
    'inbox.messages_out': 0,
    'inbox.campaign_recipients': 0,
    'telephony.enabled': False,
    'telephony.recording': False,
    'telephony.queues': False,
    'telephony.ivr': False,
    'telephony.monitoring': False,
    'telephony.extensions': 3,
    'payments.enabled': False,
    'payments.buy_links': False,
    'integrations.enabled': False,
    'integrations.sites': False,
    # Capped platform AI assistant (5+5 messages, 50,000 cost units = $0.50 ceiling, no indexing).
    'ai.enabled': True,
    **DEMO_AI_CAPS,
}

# Existing roles whose safe grants make the visitor useful across the sample applications.
VISITOR_SOURCE_ROLES = (
    'employee',
    'operations_reviewer',
    'payroll_manager',
    'expense_officer',
    'payroll_finance_manager',
    'meetings_organizer',
    'inbox_manager',
    'telephony_manager',
)

DEMO_DEPARTMENTS = (
    ('exec', 'الإدارة التنفيذية', 'admin'),
    ('tech', 'إدارة المشاريع والتقنية', 'pmo_mgr'),
    ('sales', 'المبيعات وتطوير الأعمال', 'sales_mgr'),
    ('fin_hr', 'المالية والموارد البشرية', 'hr_mgr'),
)

DEMO_USERS = (
    {
        'key': 'admin',
        'is_visitor': True,
        'name': 'طارق المنصور',
        'login': f'demo@{EMAIL_DOMAIN}',
        'mobile': '+966500000001',
        'iban': 'SA7180000010101010100001',
        'job_title': 'الرئيس التنفيذي',
        'department': 'exec',
        'manager_key': None,
        'branch_access': True,
        'roles': (),  # Derived from the safe grants of the existing entitled roles.
        'basic_wage': 22000.0,
        'hire_days_ago': 400,
        'bank_xmlid': 'liwan_hr.bank_rajhi',
    },
    {
        'key': 'pmo_mgr',
        'is_visitor': False,
        'name': 'سارة العتيبي',
        'login': f'sara.alotaibi@{EMAIL_DOMAIN}',
        'mobile': '+966500000002',
        'iban': 'SA3310000020202020200002',
        'job_title': 'مديرة مكتب المشاريع',
        'department': 'tech',
        'manager_key': 'admin',
        'branch_access': True,
        'roles': ('employee', 'pmo_manager', 'meetings_organizer', 'operations_reviewer'),
        'basic_wage': 16500.0,
        'hire_days_ago': 360,
        'bank_xmlid': 'liwan_hr.bank_snb',
    },
    {
        'key': 'hr_mgr',
        'is_visitor': False,
        'name': 'نورة القحطاني',
        'login': f'noura.alqahtani@{EMAIL_DOMAIN}',
        'mobile': '+966500000003',
        'iban': 'SA7445000030303030300003',
        'job_title': 'مديرة الموارد البشرية والعمليات',
        'department': 'fin_hr',
        'manager_key': 'admin',
        'branch_access': True,
        'roles': ('employee', 'hr_manager', 'payroll_manager', 'operations_manager', 'operations_reviewer', 'documents_manager'),
        'basic_wage': 15500.0,
        'hire_days_ago': 340,
        'bank_xmlid': 'liwan_hr.bank_riyad',
    },
    {
        'key': 'fin_mgr',
        'is_visitor': False,
        'name': 'فهد الدوسري',
        'login': f'fahad.aldosari@{EMAIL_DOMAIN}',
        'mobile': '+966500000004',
        'iban': 'SA5620000040404040400004',
        'job_title': 'المدير المالي والمشتريات',
        'department': 'fin_hr',
        'manager_key': 'admin',
        'branch_access': True,
        'roles': ('employee', 'finance_manager', 'purchase_manager', 'expense_officer', 'payroll_finance_manager', 'operations_reviewer'),
        'basic_wage': 17000.0,
        'hire_days_ago': 320,
        'bank_xmlid': 'liwan_hr.bank_sab',
    },
    {
        'key': 'sales_mgr',
        'is_visitor': False,
        'name': 'خالد الشمري',
        'login': f'khalid.alshammari@{EMAIL_DOMAIN}',
        'mobile': '+966500000005',
        'iban': 'SA6580000050505050500005',
        'job_title': 'مدير المبيعات وتطوير الأعمال',
        'department': 'sales',
        'manager_key': 'admin',
        'branch_access': True,
        'roles': ('employee', 'crm_manager', 'sales_manager'),
        'basic_wage': 15000.0,
        'hire_days_ago': 290,
        'bank_xmlid': 'liwan_hr.bank_rajhi',
    },
    {
        'key': 'ops_lead',
        'is_visitor': False,
        'name': 'عبدالله الحربي',
        'login': f'abdullah.alharbi@{EMAIL_DOMAIN}',
        'mobile': '+966500000006',
        'iban': 'SA2710000060606060600006',
        'job_title': 'مشرف التشغيل والمخزون والدعم',
        'department': 'tech',
        'manager_key': 'pmo_mgr',
        'branch_access': True,
        'roles': ('employee', 'inventory_manager', 'helpdesk_supervisor', 'appointments_manager'),
        'basic_wage': 12500.0,
        'hire_days_ago': 240,
        'bank_xmlid': 'liwan_hr.bank_snb',
    },
    {
        'key': 'support_agent',
        'is_visitor': False,
        'name': 'ريم الزهراني',
        'login': f'reem.alzahrani@{EMAIL_DOMAIN}',
        'mobile': '+966500000007',
        'iban': 'SA6845000070707070700007',
        'job_title': 'أخصائية مبيعات وخدمة عملاء',
        'department': 'sales',
        'manager_key': 'sales_mgr',
        'branch_access': False,
        'roles': ('employee', 'helpdesk_agent', 'crm_agent', 'sales_agent'),
        'basic_wage': 8500.0,
        'hire_days_ago': 160,
        'bank_xmlid': 'liwan_hr.bank_alinma',
    },
    {
        'key': 'dev_eng',
        'is_visitor': False,
        'name': 'عمر الغامدي',
        'login': f'omar.alghamdi@{EMAIL_DOMAIN}',
        'mobile': '+966500000008',
        'iban': 'SA5020000080808080800008',
        'job_title': 'مهندس أنظمة وتكامل',
        'department': 'tech',
        'manager_key': 'pmo_mgr',
        'branch_access': True,
        'roles': ('employee', 'documents_manager'),
        'basic_wage': 11500.0,
        'hire_days_ago': 120,
        'bank_xmlid': 'liwan_hr.bank_anb',
    },
)

DEMO_CUSTOMERS = (
    {
        'key': 'almadar',
        'name': 'شركة المدار للتطوير العقاري',
        'phone': '+966551100101',
        'email': 'procurement@almadar.example.sa',
        'city': 'الرياض',
        'street': 'طريق الملك سلمان، حي الملقا',
        'vat': '310200100100003',
        'contact': {'name': 'م. وليد القحطاني', 'phone': '+966551100111', 'email': 'waleed@almadar.example.sa', 'function': 'مدير تقنية المعلومات'},
    },
    {
        'key': 'alsadeem',
        'name': 'مجموعة السديم للخدمات اللوجستية',
        'phone': '+966551100102',
        'email': 'ops@alsadeem.example.sa',
        'city': 'جدة',
        'street': 'طريق المدينة المنورة، حي الشاطئ',
        'vat': '310200100200003',
        'contact': {'name': 'أ. ريم الشهري', 'phone': '+966551100112', 'email': 'reem@alsadeem.example.sa', 'function': 'مديرة العمليات'},
    },
    {
        'key': 'nakheel',
        'name': 'مستشفى النخيل التخصصي',
        'phone': '+966551100103',
        'email': 'it@alnakheel-hospital.example.sa',
        'city': 'الرياض',
        'street': 'طريق التخصصي، حي الرحمانية',
        'vat': '310200100300003',
    },
    {
        'key': 'ofoq',
        'name': 'شركة أفق للتجارة والتوزيع',
        'phone': '+966551100104',
        'email': 'info@ofoq-trading.example.sa',
        'city': 'الدمام',
        'street': 'طريق الملك فهد، حي الفيصلية',
        'vat': '310200100400003',
    },
    {
        'key': 'rawafed',
        'name': 'شركة روافد للصناعات الغذائية',
        'phone': '+966551100105',
        'email': 'supply@rawafed-food.example.sa',
        'city': 'الرياض',
        'street': 'المدينة الصناعية الثانية',
        'vat': '310200100500003',
    },
    {
        'key': 'future_academy',
        'name': 'أكاديمية المستقبل للتدريب',
        'phone': '+966551100106',
        'email': 'hello@future-academy.example.sa',
        'city': 'جدة',
        'street': 'شارع التحلية، حي الأندلس',
        'vat': '310200100600003',
    },
)

DEMO_VENDORS = (
    {
        'key': 'cloud_arabia',
        'name': 'شركة تقنيات السحابة العربية',
        'phone': '+966552200201',
        'email': 'billing@cloud-arabia.example.sa',
        'city': 'الرياض',
        'street': 'واجهة الرياض للأعمال',
        'vat': '310300200100003',
    },
    {
        'key': 'modern_office',
        'name': 'مؤسسة الإمداد المكتبي الحديث',
        'phone': '+966552200202',
        'email': 'orders@modern-office.example.sa',
        'city': 'الرياض',
        'street': 'طريق خريص، حي السليمانية',
        'vat': '310300200200003',
    },
    {
        'key': 'adv_networks',
        'name': 'شركة الأنظمة الشبكية المتقدمة',
        'phone': '+966552200203',
        'email': 'sales@adv-networks.example.sa',
        'city': 'جدة',
        'street': 'طريق الأمير سلطان، حي النهضة',
        'vat': '310300200300003',
    },
)

DEMO_PRODUCTS = (
    {
        'key': 'consult',
        'name': 'استشارة تحول رقمي وتحليل أعمال',
        'type': 'service',
        'is_storable': False,
        'list_price': 4500.0,
        'standard_price': 2000.0,
        'crm_package': True,
        'description_sale': 'دراسة الإجراءات التشغيلية وخارطة طريق التحول الرقمي للمنشأة.',
    },
    {
        'key': 'cloud_dev',
        'name': 'تطوير وتكامل نظام سحابي مخصص',
        'type': 'service',
        'is_storable': False,
        'list_price': 18000.0,
        'standard_price': 9000.0,
        'crm_package': True,
        'description_sale': 'تصميم وتنفيذ وربط الحلول السحابية ولوحات التقارير التنفيذية.',
    },
    {
        'key': 'sla_support',
        'name': 'عقد دعم فني وصيانة شهري (SLA)',
        'type': 'service',
        'is_storable': False,
        'list_price': 6000.0,
        'standard_price': 2500.0,
        'crm_package': True,
        'description_sale': 'دعم فني استباقي مع زمن استجابة مضمون على مدار أيام العمل.',
    },
    {
        'key': 'training',
        'name': 'تدريب وتأهيل فرق التشغيل',
        'type': 'service',
        'is_storable': False,
        'list_price': 3500.0,
        'standard_price': 1500.0,
        'crm_package': False,
        'description_sale': 'ورش عمل تطبيقية باللغة العربية لفرق العمل والمشرفين.',
    },
    {
        'key': 'server_2u',
        'name': 'جهاز خادم شبكي Rack Server 2U',
        'type': 'consu',
        'is_storable': True,
        'list_price': 14500.0,
        'standard_price': 10200.0,
        'crm_package': False,
        'description_sale': 'خادم مؤسسي مزدوج المعالج مع وحدتي تغذية احتياطيتين.',
    },
    {
        'key': 'wifi_ap',
        'name': 'نقطة وصول لاسلكية مؤسسية Wi-Fi 6E',
        'type': 'consu',
        'is_storable': True,
        'list_price': 1850.0,
        'standard_price': 1200.0,
        'crm_package': False,
        'description_sale': 'نقطة وصول عالية الكثافة للمكاتب والمستشفيات مع إدارة مركزية.',
    },
    {
        'key': 'barcode_scanner',
        'name': 'جهاز قارئ باركود صناعي لاسلكي',
        'type': 'consu',
        'is_storable': True,
        'list_price': 950.0,
        'standard_price': 600.0,
        'crm_package': False,
        'description_sale': 'قارئ ثنائي الأبعاد مقاوم للصدمات للمستودعات ونقاط الاستلام.',
    },
    {
        'key': 'laptop_biz',
        'name': 'حاسوب محمول للأعمال (16GB / 512GB)',
        'type': 'consu',
        'is_storable': True,
        'list_price': 4200.0,
        'standard_price': 3100.0,
        'crm_package': False,
        'description_sale': 'حاسوب أعمال خفيف الوزن مع ضمان ثلاث سنوات في المملكة.',
    },
)

DEMO_DOCUMENTS = (
    {
        'title': 'سياسة الإجازات والعمل المرن',
        'filename': 'سياسة الإجازات والعمل المرن.txt',
        'body': '<p>اللائحة المعتمدة للإجازات السنوية والعمل المرن في شركة الروابي للحلول التقنية وفق نظام العمل السعودي.</p>',
        'content': (
            'سياسة الإجازات والعمل المرن — شركة الروابي للحلول التقنية\n'
            '1. يستحق الموظف إجازة سنوية مدفوعة الأجر لا تقل عن 21 يومًا.\n'
            '2. تُرفع طلبات الإجازة عبر نظام ليوان قبل موعدها بخمسة أيام عمل على الأقل.\n'
            '3. يتيح نظام العمل المرن بدء الدوام بين الساعة 8:00 و9:30 صباحًا بموافقة المدير المباشر.\n'
        ),
    },
    {
        'title': 'نموذج العرض الفني والمالي القياسي',
        'filename': 'نموذج عرض فني قياسي.txt',
        'body': '<p>القالب الموحد لإعداد العروض الفنية والمالية لعملاء التحول الرقمي والبنية الشبكية.</p>',
        'content': (
            'نموذج العرض الفني والمالي — شركة الروابي\n'
            '- ملخص النطاق والأهداف القابلة للقياس.\n'
            '- الجدول الزمني ومراحل التسليم ومخرجات كل مرحلة.\n'
            '- التكلفة بالريال السعودي شاملة ضريبة القيمة المضافة 15%.\n'
        ),
    },
    {
        'title': 'دليل إجراءات المشتريات والاعتمادات',
        'filename': 'دليل إجراءات المشتريات.txt',
        'body': '<p>ضوابط طلبات الشراء، عروض الأسعار، وسلسلة الاعتماد المالي والتنفيذي.</p>',
        'content': (
            'دليل إجراءات المشتريات والاعتمادات\n'
            '1. أي طلب أصول تقنية يمر بمراجعة الإدارة المالية ثم اعتماد الإدارة التنفيذية.\n'
            '2. يُطابق محضر الاستلام المخزني مع أمر الشراء قبل اعتماد فاتورة المورد.\n'
        ),
    },
    {
        'title': 'ميثاق مشروع التحول الرقمي لعمليات المدار',
        'filename': 'ميثاق مشروع التحول الرقمي.txt',
        'body': '<p>وثيقة نطاق وأهداف ومخرجات مشروع التحول الرقمي مع شركة المدار للتطوير العقاري.</p>',
        'content': (
            'ميثاق مشروع التحول الرقمي لعمليات المدار\n'
            'الراعي: طارق المنصور | مدير المشروع: سارة العتيبي\n'
            'الهدف: أتمتة دورة المبيعات والمشاريع والتقارير التنفيذية خلال 90 يومًا.\n'
        ),
    },
)

# Provider identifiers of the sample WhatsApp channel and its account; neither exists at Meta.
DEMO_WHATSAPP_ACCOUNT_ID = '200000000000001'
DEMO_WHATSAPP_NUMBER_ID = '100000000000001'

# (customer key, ((direction, minutes ago, body), ...)); the customer's contact and phone come from DEMO_CUSTOMERS.
DEMO_CONVERSATIONS = (
    ('almadar', (
        ('in', 190, 'السلام عليكم، متى موعد تسليم لوحة المؤشرات التنفيذية؟'),
        ('out', 175, 'وعليكم السلام م. وليد، التسليم المبدئي خلال أسبوعين بإذن الله.'),
        ('in', 25, 'ممتاز، أرجو إرسال جدول العرض التوضيحي قبل الاجتماع.'),
    )),
    ('alsadeem', (
        ('in', 320, 'نواجه رسالة خطأ عند تبديل الفرع في النظام.'),
        ('out', 300, 'وصلتنا الملاحظة أ. ريم، وفتحنا تذكرة دعم لمتابعتها اليوم.'),
    )),
    ('nakheel', (
        ('in', 95, 'نحتاج عرض سعر لتوسعة سعة التخزين السحابي.'),
    )),
    ('ofoq', (
        ('in', 1500, 'هل يتوفر جهاز قارئ الباركود للتسليم هذا الأسبوع؟'),
        ('out', 1480, 'نعم متوفر، ويمكن التسليم في الدمام خلال ثلاثة أيام عمل.'),
    )),
)

# (number, user key); the count is the `telephony.extensions` limit.
DEMO_EXTENSIONS = (('101', 'admin'), ('102', 'ops_lead'), ('103', 'support_agent'))
DEMO_QUEUE_NUMBER = '700'
DEMO_LINE_NUMBER = '+966500000100'

# (customer key, direction, state, user key, working days ago, Riyadh hour, wait seconds, talk seconds)
DEMO_CALLS = (
    ('almadar', 'in', 'ended', 'admin', 1, 9, 12, 260),
    ('alsadeem', 'in', 'ended', 'support_agent', 1, 11, 25, 410),
    ('nakheel', 'in', 'missed', 'support_agent', 2, 10, 45, 0),
    ('ofoq', 'out', 'ended', 'ops_lead', 2, 14, 8, 185),
    ('rawafed', 'in', 'ended', 'ops_lead', 3, 9, 18, 320),
    ('future_academy', 'out', 'ended', 'admin', 3, 13, 10, 150),
    ('almadar', 'out', 'ended', 'support_agent', 4, 15, 6, 95),
    ('alsadeem', 'in', 'missed', 'admin', 5, 12, 60, 0),
)

EXPECTED_MINIMUM_COUNTS = {
    'companies': 2,
    'users': 8,
    'parties': 9,
    'products': 8,
    'stock_quants': 4,
    'stock_pickings': 3,
    'purchase_orders': 3,
    'posted_moves': 7,
    'payments': 4,
    'budgets': 1,
    'sale_orders': 4,
    'crm_leads': 6,
    'projects': 3,
    'milestones': 5,
    'project_changes': 1,
    'personal_tasks': 4,
    'employees': 8,
    'compensations': 8,
    'leaves': 2,
    'payslip_runs': 1,
    'expense_claims': 1,
    'helpdesk_tickets': 5,
    'documents': 4,
    'operation_processes': 2,
    'operation_requests': 3,
    'meetings': 3,
    'meeting_resolutions': 2,
    'appointments': 3,
    'chat_channels': 3,
    'integration_connections': 1,
    'inbox_channels': 1,
    'inbox_conversations': 4,
    'inbox_messages': 8,
    'inbox_cycles': 4,
    'telephony_lines': 1,
    'telephony_extensions': 3,
    'telephony_queues': 1,
    'telephony_ivr_menus': 1,
    'telephony_calls': 8,
    'inbox_report_days': 1,
}


def validate_iban(value: str) -> bool:
    """Return True when ``value`` is a compact, upper-case, ISO-13616 valid Saudi IBAN."""
    if not isinstance(value, str) or not SAUDI_IBAN_RE.fullmatch(value):
        return False
    rearranged = value[4:] + value[:4]
    digits = ''.join(str(int(char, 36)) for char in rearranged)
    return int(digits) % 97 == 1


def validate_saudi_mobile(value: str) -> bool:
    """Return True when ``value`` is an E.164 Saudi mobile number (``+9665XXXXXXXX``)."""
    return isinstance(value, str) and bool(SAUDI_MOBILE_RE.fullmatch(value))


def validate_saudi_vat(value: str) -> bool:
    """Return True when ``value`` matches the 15-digit Saudi VAT format (``3...3``)."""
    return isinstance(value, str) and bool(SAUDI_VAT_RE.fullmatch(value))


def validate_target_database(dbname: str) -> None:
    """Refuse every database but the golden demo template build and, on a local run, the one named in the environment."""
    if isinstance(dbname, str) and dbname not in FORBIDDEN_DATABASES:
        if DEMO_BUILD_DATABASE_RE.fullmatch(dbname):
            return
        if LOCAL_DATABASE_RE.fullmatch(dbname) and dbname == os.environ.get(LOCAL_DATABASE_ENV):
            return
    raise SystemExit(
        f'seed_demo refuses database {dbname!r}: only liwan_demo_template_*_build'
        f' or the {LOCAL_DATABASE_ENV} scratch database is allowed',
    )


def is_saudi_workday(day: date) -> bool:
    """Sunday (6) through Thursday (3) are Saudi working days; Friday (4) and Saturday (5) are weekend."""
    return day.weekday() not in (4, 5)


def next_saudi_workday(anchor: date, offset_days: int) -> date:
    """Return the first Saudi working day on or after ``anchor + timedelta(days=offset_days)``."""
    day = anchor + timedelta(days=offset_days)
    while not is_saudi_workday(day):
        day += timedelta(days=1)
    return day


def prev_saudi_workday(anchor: date, offset_days: int) -> date:
    """Return the latest Saudi working day on or before ``anchor - timedelta(days=offset_days)``."""
    day = anchor - timedelta(days=offset_days)
    while not is_saudi_workday(day):
        day -= timedelta(days=1)
    return day


def riyadh_to_utc(day: date, hour: int, minute: int = 0) -> datetime:
    """Convert an Asia/Riyadh wall-clock date/time into a naive UTC datetime for Odoo."""
    return datetime.combine(day, time(hour, minute)) - timedelta(hours=RIYADH_UTC_OFFSET_HOURS)


def resolve_demo_features(registry_map: dict[str, dict], *, installed_modules: set[str] | None = None) -> dict:
    """Validate and shape ``DEMO_FEATURES`` against a feature registry map.

    - Keeps every key registered in ``registry_map``.
    - Rejects type mismatches (boolean vs integer/None limit).
    - Fails loudly if any required platform key is missing from ``DEMO_FEATURES``.
    - Closes any unlisted installed application key (boolean -> ``False``, limit -> ``0``).
    """
    result = {}
    for key, value in DEMO_FEATURES.items():
        definition = registry_map.get(key)
        if not definition:
            continue
        if definition['type'] == 'boolean':
            if not isinstance(value, bool):
                raise ValueError(f'demo feature {key!r} must be a boolean, got {value!r}')
        elif value is not None and (isinstance(value, bool) or not isinstance(value, int) or value < 0):
            raise ValueError(f'demo limit {key!r} must be a non-negative int or None, got {value!r}')
        result[key] = value

    missing_platform = []
    for key, definition in sorted(registry_map.items()):
        module_id = definition['module']
        if key in result:
            continue
        if module_id == 'liwan_platform':
            missing_platform.append(key)
            continue
        if installed_modules is None or module_id in installed_modules:
            result[key] = False if definition['type'] == 'boolean' else 0
    if missing_platform:
        raise ValueError(f'DEMO_FEATURES is missing platform keys: {", ".join(missing_platform)}')
    return result


def build_profile_policy_vals(features: dict, *, current_revision: int = 0) -> dict:
    """Build the operator policy write payload for ``liwan.tenant.profile``.

    Never includes immutable ``commercial_mode`` or ``entitlement_source``. It marks the workspace a demo with
    no expiry: the sealed golden template stays active while seeded, and the clone sets its own expiry.
    """
    return {
        'solution': 'platform',
        'tier': 'enterprise',
        'status': 'active',
        'suspension_reason': False,
        'valid_until': False,
        'commercial_valid_until': False,
        'features': features,
        'retained_read_features': sorted(
            {k for k, v in features.items() if v is True} | (set(DEMO_READ_ONLY_KEYS) & set(features)),
        ),
        'terminology': {},
        'policy_revision': max(int(current_revision or 0), 1),
        'is_demo': True,
        'demo_expires_at': False,
        'support_access_enabled': False,
    }


def _seed_context(env, **extra):
    return env(context={
        **env.context,
        'tracking_disable': True,
        'mail_notrack': True,
        'mail_create_nolog': True,
        'mail_create_nosubscribe': True,
        'mail_auto_subscribe_no_notify': True,
        'mail_notify_noemail': True,
        'mail_activity_quick_update': True,
        'no_mail_to_attendees': True,
        'dont_notify': True,
        'no_reset_password': True,
        **extra,
    })


def _user_env(env, user, company):
    return _seed_context(env(user=user.id), allowed_company_ids=[company.id])


def _detach_zatca_journals(env, companies):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    zatca = env.ref('l10n_sa_edi.edi_sa_zatca', raise_if_not_found=False)
    if not zatca:
        return
    journals = env['account.journal'].search([('company_id', 'in', companies.ids)])
    if journals:
        journals.write({'edi_format_ids': [Command.unlink(zatca.id)]})


def _find_vat_tax(env, company, use):
    for target in (company, company.root_id):
        tax = env['account.tax'].with_company(target).search([
            ('company_id', '=', target.id),
            ('type_tax_use', '=', use),
            ('amount_type', '=', 'percent'),
            ('amount', '=', 15),
        ], limit=1)
        if tax:
            return tax
    raise RuntimeError(f'Missing 15% {use} VAT tax for company {company.name!r}')


def _write_policy(profile, features):
    from odoo.addons.liwan_platform.models.entitlement_service import (  # noqa: PLC0415 -- odoo exists only in odoo shell
        OPERATOR_CONTEXT,
    )

    vals = build_profile_policy_vals(features, current_revision=profile.policy_revision)
    profile.with_context(**{OPERATOR_CONTEXT: True}).write(vals)


def _step_policy(env):
    profile = env['liwan.tenant.profile']._liwan_ensure_root_company()
    if profile.commercial_mode != 'saas' or profile.entitlement_source != 'control_plane':
        raise RuntimeError(
            f'Demo template requires saas/control_plane classification, got '
            f'{profile.commercial_mode!r}/{profile.entitlement_source!r}',
        )
    entitlement = env['liwan.entitlement.service']
    registry_map = env['liwan.feature.registry']._liwan_feature_map()
    installed = set(entitlement._liwan_installed_modules())
    features = entitlement._liwan_close_unlisted_features(
        resolve_demo_features(registry_map, installed_modules=installed),
    )
    _write_policy(profile, features)
    return profile, features


def _step_companies(env, profile):
    from odoo.addons.liwan_platform.models.entitlement_service import (  # noqa: PLC0415 -- odoo exists only in odoo shell
        OPERATOR_CONTEXT,
    )

    sa = env.ref('base.sa')
    sar = env.ref('base.SAR')
    root = profile.root_company_id
    root_vals = {
        'name': COMPANY_NAME,
        'country_id': sa.id,
        'currency_id': sar.id,
        'vat': COMPANY_VAT,
        'liwan_vat_registered': True,
        'account_price_include': 'tax_excluded',
        'city': 'الرياض',
        'street': 'طريق الملك فهد، حي العليا',
        'zip': '12214',
        'company_registry': COMPANY_CR,
        'email': f'info@{EMAIL_DOMAIN}',
        'phone': '+966114500100',
    }
    if 'l10n_sa_edi_building_number' in root._fields:
        root_vals['l10n_sa_edi_building_number'] = '4210'
    if 'l10n_sa_edi_plot_identification' in root._fields:
        root_vals['l10n_sa_edi_plot_identification'] = '7832'
    root.write(root_vals)

    if not env['account.account'].search([('company_ids', 'in', root.id)], limit=1):
        env['account.chart.template'].try_loading('sa', root)

    branch_ctx = {
        OPERATOR_CONTEXT: True,
        'default_country_id': sa.id,
        'default_currency_id': sar.id,
    }
    applied = profile.with_context(**branch_ctx)._liwan_apply_branches(
        'demo-seed', 'demo-seed', [{'branch_id': BRANCH_UID, 'name': BRANCH_NAME}],
    )
    branch = env['res.company'].browse(applied[0]['odoo_company_id'])
    branch_vals = {
        'name': BRANCH_NAME,
        'country_id': sa.id,
        'currency_id': sar.id,
        'vat': COMPANY_VAT,
        'city': 'جدة',
        'street': 'طريق الأمير سلطان، حي الروضة',
        'zip': '23434',
        'email': f'jeddah@{EMAIL_DOMAIN}',
        'phone': '+966126600200',
    }
    if 'l10n_sa_edi_building_number' in branch._fields:
        branch_vals['l10n_sa_edi_building_number'] = '3105'
    if 'l10n_sa_edi_plot_identification' in branch._fields:
        branch_vals['l10n_sa_edi_plot_identification'] = '6420'
    branch.write(branch_vals)

    _detach_zatca_journals(env, root | branch)
    env.cr.execute('ANALYZE account_account, account_account_res_company_rel, res_company')
    return root, branch


def _preferred_lang(env):
    for domain in (
        [('active', '=', True), ('code', 'in', ('ar_001', 'ar_SY', 'ar_SA'))],
        [('active', '=', True), ('code', 'like', 'ar%')],
    ):
        lang = env['res.lang'].search(domain, limit=1)
        if lang:
            return lang.code
    return env.ref('base.user_admin').lang or 'en_US'


def _assign_roles(env, user, role_keys, companies, roles_by_key):
    Assignment = env['liwan.access.assignment']
    wanted_ids = [roles_by_key[key].id for key in role_keys if key in roles_by_key]
    for company in companies:
        existing = Assignment.search([('user_id', '=', user.id), ('company_id', '=', company.id)])
        existing.filtered(lambda row: row.role_id.id not in wanted_ids).unlink()
        have_ids = set(existing.mapped('role_id').ids)
        for role_id in wanted_ids:
            if role_id not in have_ids:
                Assignment.create({'user_id': user.id, 'role_id': role_id, 'company_id': company.id})
    user._liwan_mark_access_managed()


def _step_visitor_role(env, roles_by_key):
    """One bounded role composed from existing application grants, never the system administrator role."""
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell
    from odoo.addons.liwan_platform.models.demo_policy import (  # noqa: PLC0415 -- odoo exists only in odoo shell
        capability_allowed,
    )

    source_keys = set(env['liwan.entitlement.service']._liwan_entitled_admin_roles()) | set(VISITOR_SOURCE_ROLES)
    permissions = env['liwan.access.permission'].browse()
    for key in source_keys:
        if key in roles_by_key:
            permissions |= roles_by_key[key].permission_ids
    permissions = permissions.filtered(lambda permission: capability_allowed(permission.key))
    # A permission must never recover authority removed from one of its dependencies.
    while True:
        selected = set(permissions.ids)
        bounded = permissions.filtered(lambda permission: set(permission.dependency_ids.ids) <= selected)
        if bounded == permissions:
            break
        permissions = bounded
    values = {
        'name_ar': 'زائر التجربة', 'name_en': 'Demo visitor',
        'type': 'built_in', 'protected': True, 'assignable': True,
        'permission_ids': [Command.set(permissions.ids)],
    }
    role = env['liwan.access.role'].search([('key', '=', 'demo_visitor')], limit=1)
    if role:
        role.write(values)
    else:
        role = env['liwan.access.role'].create({'key': 'demo_visitor', **values})
    roles_by_key[role.key] = role


def _step_users(env, root, branch):
    from odoo import Command, fields  # noqa: PLC0415 -- odoo exists only in odoo shell
    from odoo.addons.liwan_platform.models.demo_policy import (  # noqa: PLC0415 -- odoo exists only in odoo shell
        DEMO_VISITOR_XMLID,
    )

    user_lang = _preferred_lang(env)
    now_utc = fields.Datetime.now()
    access = env['liwan.access.service']
    roles_by_key = {
        role.key: role
        for role in env['liwan.access.role'].search([('company_id', 'in', (False, root.id))])
    }
    _step_visitor_role(env, roles_by_key)
    base_user_group = env.ref('base.group_user')
    employee_group = env.ref('liwan_core.group_employee')
    stock_admin = env.ref('base.user_admin')
    # The template's administrative identity is never a sample persona or an entry credential.
    stock_admin._liwan_access_write({'password': secrets.token_urlsafe(32)}, 'access.users.update')
    env['liwan.login.device']._liwan_revoke_user(stock_admin)

    users_by_key = {}
    Users = env['res.users'].with_context(no_reset_password=True)
    for spec in DEMO_USERS:
        companies = (root | branch) if spec['branch_access'] else root
        existing = env.ref(DEMO_VISITOR_XMLID, raise_if_not_found=False) if spec['is_visitor'] else False
        existing = existing or Users.with_context(active_test=False).search([('login', '=', spec['login'])], limit=1)
        if existing and existing.id in (1, stock_admin.id):
            message = 'The demo visitor must be separate from administrative identities'
            raise RuntimeError(message)
        vals = {
            'name': spec['name'], 'login': spec['login'], 'email': spec['login'],
            'lang': user_lang, 'tz': DEMO_TIMEZONE, 'notification_type': 'inbox', 'active': True,
            'company_id': root.id, 'company_ids': [Command.set(companies.ids)],
            'group_ids': [Command.set([base_user_group.id, employee_group.id])],
            'password': secrets.token_urlsafe(32),
        }
        if existing:
            existing._liwan_access_write(vals, 'access.users.update')
            user = existing
        else:
            user = Users.create(vals)
        if spec['is_visitor']:
            if not env.ref(DEMO_VISITOR_XMLID, raise_if_not_found=False):
                module, name = DEMO_VISITOR_XMLID.split('.')
                env['ir.model.data'].create({
                    'module': module, 'name': name, 'model': 'res.users', 'res_id': user.id, 'noupdate': True,
                })
            role_keys = ('employee', 'demo_visitor')
        else:
            role_keys = spec['roles']
        _assign_roles(env, user, role_keys, companies, roles_by_key)
        access._liwan_clear_branch_cache()
        user._liwan_sync_capability_groups()
        access._liwan_clear_branch_cache()
        with access._liwan_mobile_guard():
            user._liwan_access_write({
                'liwan_mobile': access._liwan_normalize_mobile(spec['mobile']),
                'liwan_mobile_verified_at': now_utc,
            }, 'access.users.update')
        users_by_key[spec['key']] = user
    return users_by_key


def _step_parties(env):
    sa = env.ref('base.sa')
    Partner = env['res.partner']
    customers = {}
    for spec in DEMO_CUSTOMERS:
        party = Partner.create({
            'name': spec['name'],
            'is_company': True,
            'liwan_party': True,
            'customer_rank': 1,
            'company_id': False,
            'country_id': sa.id,
            'city': spec['city'],
            'street': spec['street'],
            'phone': spec['phone'],
            'email': spec['email'],
            'vat': spec['vat'],
        })
        if 'contact' in spec:
            contact = spec['contact']
            Partner.create({
                'name': contact['name'],
                'is_company': False,
                'parent_id': party.id,
                'liwan_party': True,
                'company_id': False,
                'country_id': sa.id,
                'city': spec['city'],
                'phone': contact['phone'],
                'email': contact['email'],
                'function': contact['function'],
            })
        customers[spec['key']] = party

    vendors = {}
    for spec in DEMO_VENDORS:
        vendors[spec['key']] = Partner.create({
            'name': spec['name'],
            'is_company': True,
            'liwan_party': True,
            'supplier_rank': 1,
            'company_id': False,
            'country_id': sa.id,
            'city': spec['city'],
            'street': spec['street'],
            'phone': spec['phone'],
            'email': spec['email'],
            'vat': spec['vat'],
        })
    return customers, vendors


def _step_products(env, root):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    sale_tax = _find_vat_tax(env, root, 'sale')
    purchase_tax = _find_vat_tax(env, root, 'purchase')
    products = {}
    crm_package_ids = []
    for spec in DEMO_PRODUCTS:
        vals = {
            'name': spec['name'],
            'type': spec['type'],
            'liwan_product': True,
            'company_id': False,
            'sale_ok': True,
            'purchase_ok': True,
            'list_price': spec['list_price'],
            'standard_price': spec['standard_price'],
            'description_sale': spec['description_sale'],
        }
        if spec['is_storable']:
            vals['is_storable'] = True
        template = env['product.template'].create(vals)
        template.with_company(root).write({
            'taxes_id': [Command.set(sale_tax.ids)],
            'supplier_taxes_id': [Command.set(purchase_tax.ids)],
        })
        products[spec['key']] = template
        if spec['crm_package']:
            crm_package_ids.append(template.id)

    crm_settings = env['liwan.crm.settings'].with_company(root)._liwan_current_or_create()
    crm_settings.write({'package_ids': [Command.set(crm_package_ids)]})
    return products


def _make_picking(env, company, picking_type, source, destination, lines, *, partner=None, validate=False):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    vals = {
        'company_id': company.id,
        'picking_type_id': picking_type.id,
        'location_id': source.id,
        'location_dest_id': destination.id,
        'move_ids': [Command.create({
            'company_id': company.id,
            'product_id': template.product_variant_id.id,
            'product_uom_qty': quantity,
            'location_id': source.id,
            'location_dest_id': destination.id,
        }) for template, quantity in lines],
    }
    if partner:
        vals['partner_id'] = partner.id
    picking = env['stock.picking'].with_company(company).create(vals)
    picking.action_confirm()
    if validate:
        for move, (_template, quantity) in zip(picking.move_ids, lines, strict=True):
            move.quantity = quantity
            move.picked = True
        picking.with_context(skip_backorder=True).button_validate()
    return picking


def _step_inventory(env, root, products, customers, vendors):
    warehouse = env['stock.warehouse'].with_company(root).search([('company_id', '=', root.id)], limit=1)
    suppliers = env.ref('stock.stock_location_suppliers')
    customers_loc = env.ref('stock.stock_location_customers')
    # Initial stock receipt (validated).
    _make_picking(
        env, root, warehouse.in_type_id, suppliers, warehouse.lot_stock_id,
        [
            (products['server_2u'], 12),
            (products['wifi_ap'], 45),
            (products['barcode_scanner'], 30),
            (products['laptop_biz'], 18),
        ],
        partner=vendors['adv_networks'], validate=True,
    )
    # Validated outbound delivery.
    _make_picking(
        env, root, warehouse.out_type_id, warehouse.lot_stock_id, customers_loc,
        [(products['wifi_ap'], 4), (products['laptop_biz'], 2)],
        partner=customers['almadar'], validate=True,
    )
    # Open/ready incoming receipt waiting for warehouse action.
    _make_picking(
        env, root, warehouse.in_type_id, suppliers, warehouse.lot_stock_id,
        [(products['barcode_scanner'], 10)],
        partner=vendors['adv_networks'], validate=False,
    )


def _step_purchasing(env, root, products, vendors, today):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    purchase_tax = _find_vat_tax(env, root, 'purchase')
    PurchaseOrder = env['purchase.order'].with_company(root)

    def make_po(vendor, order_day, lines, *, confirm=False, receive=False):
        po = PurchaseOrder.create({
            'company_id': root.id,
            'partner_id': vendor.id,
            'date_order': riyadh_to_utc(order_day, 10),
            'order_line': [Command.create({
                'product_id': template.product_variant_id.id,
                'name': label or template.name,
                'product_qty': qty,
                'price_unit': price,
                'date_planned': riyadh_to_utc(order_day + timedelta(days=5), 12),
                'tax_ids': [Command.set(purchase_tax.ids)],
            }) for template, qty, price, label in lines],
        })
        if confirm:
            po.button_confirm()
            if receive:
                for picking in po.picking_ids.filtered(lambda p: p.state not in ('done', 'cancel')):
                    for move in picking.move_ids:
                        move.quantity = move.product_uom_qty
                        move.picked = True
                    picking.with_context(skip_backorder=True).button_validate()
        return po

    make_po(
        vendors['adv_networks'], today - timedelta(days=18),
        [
            (products['server_2u'], 5, 10200.0, None),
            (products['wifi_ap'], 15, 1200.0, None),
        ],
        confirm=True, receive=True,
    )
    make_po(
        vendors['cloud_arabia'], today - timedelta(days=12),
        [(products['cloud_dev'], 1, 12000.0, 'استضافة وبنية سحابية للربع الحالي')],
        confirm=True,
    )
    make_po(
        vendors['modern_office'], today - timedelta(days=2),
        [(products['laptop_biz'], 6, 3100.0, None)],
        confirm=False,
    )


def _register_payment(env, move, pay_date, *, amount=None):
    company = move.company_id
    bank_journal = env['account.journal'].with_company(company).search(
        [('company_id', '=', company.id), ('type', '=', 'bank')], limit=1,
    )
    wizard_vals = {'payment_date': pay_date, 'group_payment': False}
    if bank_journal:
        wizard_vals['journal_id'] = bank_journal.id
    if amount is not None:
        wizard_vals['amount'] = amount
    register = env['account.payment.register'].with_company(company).with_context(
        active_model='account.move', active_ids=move.ids,
    )
    return register.create(wizard_vals)._create_payments()


def _step_finance(env, root, branch, products, customers, vendors, today):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    # Guarantee ZATCA is detached on both companies before posting Saudi VAT invoices.
    _detach_zatca_journals(env, root | branch)

    def make_move(company, move_type, partner, inv_date, due_date, lines, *, post=True):
        use = 'sale' if move_type == 'out_invoice' else 'purchase'
        tax = _find_vat_tax(env, company, use)
        journal_type = 'sale' if move_type == 'out_invoice' else 'purchase'
        journal = env['account.journal'].with_company(company).search(
            [('company_id', '=', company.id), ('type', '=', journal_type)], order='sequence, id', limit=1,
        )
        move = env['account.move'].with_company(company).create({
            'move_type': move_type,
            'company_id': company.id,
            'journal_id': journal.id,
            'partner_id': partner.id,
            'invoice_date': inv_date,
            'invoice_date_due': due_date,
            'invoice_line_ids': [Command.create({
                'product_id': template.product_variant_id.id,
                'name': label or template.name,
                'quantity': qty,
                'price_unit': price,
                'tax_ids': [Command.set(tax.ids)],
            }) for template, qty, price, label in lines],
        })
        if post:
            move.action_post()
        return move

    # 4 posted customer invoices (3 on root, 1 on Jeddah branch) + 1 draft.
    inv1 = make_move(
        root, 'out_invoice', customers['almadar'], today - timedelta(days=26), today + timedelta(days=4),
        [(products['cloud_dev'], 1, 18000.0, None), (products['wifi_ap'], 3, 1850.0, None)],
    )
    _register_payment(env, inv1, today - timedelta(days=20))

    inv2 = make_move(
        root, 'out_invoice', customers['nakheel'], today - timedelta(days=18), today + timedelta(days=12),
        [(products['sla_support'], 2, 6000.0, None), (products['server_2u'], 1, 14500.0, None)],
    )
    _register_payment(env, inv2, today - timedelta(days=12))

    inv3 = make_move(
        root, 'out_invoice', customers['alsadeem'], today - timedelta(days=14), today + timedelta(days=16),
        [(products['consult'], 2, 4500.0, None), (products['laptop_biz'], 2, 4200.0, None)],
    )
    _register_payment(env, inv3, today - timedelta(days=7), amount=round(inv3.amount_total / 2.0, 2))

    make_move(
        branch, 'out_invoice', customers['future_academy'], today - timedelta(days=4), today + timedelta(days=15),
        [(products['training'], 2, 3500.0, None)],
    )
    make_move(
        root, 'out_invoice', customers['ofoq'], today, today + timedelta(days=30),
        [(products['laptop_biz'], 4, 4200.0, None)],
        post=False,
    )

    # 3 posted vendor bills (2 paid, 1 open).
    bill1 = make_move(
        root, 'in_invoice', vendors['cloud_arabia'], today - timedelta(days=20), today + timedelta(days=10),
        [(products['cloud_dev'], 1, 12000.0, 'خدمات البنية السحابية الشهرية')],
    )
    _register_payment(env, bill1, today - timedelta(days=15))

    bill2 = make_move(
        root, 'in_invoice', vendors['adv_networks'], today - timedelta(days=12), today + timedelta(days=18),
        [(products['wifi_ap'], 5, 1200.0, None)],
    )
    _register_payment(env, bill2, today - timedelta(days=8))

    make_move(
        root, 'in_invoice', vendors['modern_office'], today - timedelta(days=5), today + timedelta(days=10),
        [(products['laptop_biz'], 3, 3100.0, None)],
    )

    # Annual budget covering income and operating expense accounts.
    year_start = date(today.year, 1, 1)
    year_end = date(today.year, 12, 31)
    budget = env['mis.budget.by.account'].with_company(root).create({
        'name': f'الميزانية التقديرية {today.year}',
        'date_from': year_start,
        'date_to': year_end,
        'company_id': root.id,
    })
    budget_service = env['liwan.finance.budget']
    Account = env['account.account'].with_company(root)
    for account_type, base_amount in (('income', 450000.0), ('expense', 120000.0)):
        accounts = Account.search([('company_ids', 'in', root.ids), ('account_type', '=', account_type)], limit=4)
        for index, account in enumerate(accounts):
            env['mis.budget.by.account.item'].with_company(root).create({
                'budget_id': budget.id,
                'company_id': root.id,
                'name': account.name,
                'account_id': account.id,
                'date_from': year_start,
                'date_to': year_end,
                **budget_service._liwan_amount_values(account, base_amount - (index * 15000.0)),
            })


def _step_sales(env, root, branch, products, customers, users, today):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    def make_so(company, customer, salesperson, lines, *, validity_days=None, mode='draft'):
        tax = _find_vat_tax(env, company, 'sale')
        vals = {
            'company_id': company.id,
            'partner_id': customer.id,
            'user_id': salesperson.id,
            'liwan_staff_document': True,
            'order_line': [Command.create({
                'product_id': template.product_variant_id.id,
                'name': template.name,
                'product_uom_qty': qty,
                'price_unit': template.list_price,
                'tax_ids': [Command.set(tax.ids)],
            }) for template, qty in lines],
        }
        if validity_days is not None:
            vals['validity_date'] = today + timedelta(days=validity_days)
        order = env['sale.order'].with_company(company).create(vals)
        if mode == 'confirm':
            order.action_confirm()
        elif mode == 'sent':
            order.write({'state': 'sent'})
        return order

    make_so(
        root, customers['almadar'], users['sales_mgr'],
        [(products['cloud_dev'], 1), (products['wifi_ap'], 5)],
        mode='confirm',
    )
    make_so(
        root, customers['nakheel'], users['sales_mgr'],
        [(products['sla_support'], 3), (products['server_2u'], 2)],
        mode='confirm',
    )
    make_so(
        root, customers['ofoq'], users['support_agent'],
        [(products['laptop_biz'], 4), (products['barcode_scanner'], 10)],
        validity_days=14, mode='sent',
    )
    make_so(
        root, customers['alsadeem'], users['sales_mgr'],
        [(products['consult'], 1), (products['training'], 1)],
        validity_days=21, mode='draft',
    )
    make_so(
        branch, customers['future_academy'], users['sales_mgr'],
        [(products['training'], 2)],
        validity_days=14, mode='draft',
    )


def _step_crm(env, root, products, customers, users, today):
    stage_new = env.ref('liwan_crm.stage_new')
    stage_contacted = env.ref('liwan_crm.stage_contacted')
    stage_interested = env.ref('liwan_crm.stage_interested')
    stage_won = env.ref('liwan_crm.stage_won')
    sources = env['utm.source'].search([], limit=4)

    def source_at(idx):
        return sources[idx % len(sources)].id if sources else False

    Lead = env['crm.lead'].with_company(root)
    specs = (
        {
            'name': 'طلب عرض تحول رقمي — شركة البنيان الحديث',
            'contact_name': 'م. سلطان العنزي',
            'phone': '+966541000101',
            'email_from': 'sultan@albunyan.example.sa',
            'stage_id': stage_new.id,
            'user_id': False,
            'liwan_package_id': products['consult'].id,
            'liwan_list_price': 36000.0,
            'liwan_final_price': 36000.0,
            'source_id': source_at(0),
        },
        {
            'name': 'تجهيز شبكة الفروع — مجموعة الوفاق التجارية',
            'contact_name': 'أ. ماجد الشهري',
            'phone': '+966541000102',
            'email_from': 'majed@alwifaq.example.sa',
            'stage_id': stage_new.id,
            'user_id': users['support_agent'].id,
            'liwan_package_id': products['sla_support'].id,
            'liwan_list_price': 24000.0,
            'liwan_final_price': 24000.0,
            'source_id': source_at(1),
        },
        {
            'name': 'توريد أجهزة باركود ومخازن — شركة أفق',
            'contact_name': 'أ. بدر السبيعي',
            'phone': '+966541000103',
            'email_from': 'badr@ofoq-trading.example.sa',
            'stage_id': stage_contacted.id,
            'user_id': users['support_agent'].id,
            'liwan_package_id': products['consult'].id,
            'liwan_list_price': 18500.0,
            'liwan_final_price': 18500.0,
            'liwan_next_call_at': riyadh_to_utc(next_saudi_workday(today, 1), 11),
            'source_id': source_at(2),
        },
        {
            'name': 'نظام سحابي متكامل لإدارة الأصول — شركة روافد',
            'contact_name': 'م. عبدالعزيز المطيري',
            'phone': '+966541000104',
            'email_from': 'aziz@rawafed-food.example.sa',
            'stage_id': stage_interested.id,
            'user_id': users['sales_mgr'].id,
            'liwan_package_id': products['cloud_dev'].id,
            'liwan_list_price': 90000.0,
            'liwan_discount_percent': 5.56,
            'liwan_final_price': 85000.0,
            'source_id': source_at(3),
        },
        {
            'name': 'عقد تشغيل وصيانة سنوي — مستشفى النخيل',
            'contact_name': 'د. ناصر السالم',
            'phone': '+966541000105',
            'email_from': 'nasser@alnakheel-hospital.example.sa',
            'stage_id': stage_interested.id,
            'user_id': users['sales_mgr'].id,
            'liwan_package_id': products['sla_support'].id,
            'liwan_list_price': 42000.0,
            'liwan_final_price': 42000.0,
            'source_id': source_at(0),
        },
        {
            'name': 'مشروع بوابة المدار للتحول الرقمي',
            'contact_name': 'م. وليد القحطاني',
            'partner_id': customers['almadar'].id,
            'phone': '+966541000106',
            'email_from': 'waleed@almadar.example.sa',
            'stage_id': stage_won.id,
            'user_id': users['sales_mgr'].id,
            'liwan_package_id': products['cloud_dev'].id,
            'liwan_list_price': 64000.0,
            'liwan_final_price': 64000.0,
            'source_id': source_at(1),
            'won': True,
        },
    )
    for spec in specs:
        data = dict(spec)
        won = data.pop('won', False)
        lead = Lead.create({'type': 'opportunity', 'company_id': root.id, **data})
        if won:
            lead.action_set_won()


def _step_pmo(env, root, customers, users, today):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    ProjectType = env['liwan.project.type'].with_company(root)
    types = {row.seed_key: row for row in ProjectType.search([('company_id', '=', root.id)])}
    OwningUnit = env['liwan.project.owning.unit'].with_company(root)
    unit_digital = OwningUnit.create({'name': 'إدارة التحول الرقمي', 'company_id': root.id, 'sequence': 10})
    unit_ops = OwningUnit.create({'name': 'إدارة التشغيل والخدمات', 'company_id': root.id, 'sequence': 20})

    stage_defs = (
        ('new', 'جديد', False, 10),
        ('progress', 'قيد التنفيذ', False, 20),
        ('review', 'مراجعة', False, 30),
        ('done', 'منجز', True, 40),
    )

    def create_project(name, *, partner=None, type_key='technical', unit=None, budget=100000.0, priority='high'):
        project = env['project.project'].with_company(root).create({
            'name': name,
            'company_id': root.id,
            'partner_id': partner.id if partner else False,
            'user_id': users['pmo_mgr'].id,
            'liwan_sponsor_id': users['admin'].id,
            'liwan_type_id': types.get(type_key).id if types.get(type_key) else False,
            'liwan_owning_unit_id': unit.id if unit else False,
            'liwan_priority': priority,
            'liwan_budget_state': 'estimate',
            'liwan_budget_amount': budget,
            'liwan_planning_enabled': True,
            'liwan_governance_enabled': True,
            'liwan_finance_enabled': True,
            'allow_milestones': True,
            'privacy_visibility': 'employees',
            'date_start': today - timedelta(days=30),
            'date': today + timedelta(days=60),
        })
        stages = {}
        for key, label, fold, seq in stage_defs:
            stages[key] = env['project.task.type'].with_company(root).create({
                'name': label, 'fold': fold, 'sequence': seq, 'project_ids': [Command.link(project.id)],
            })
        return project, stages

    admin_env = _user_env(env, users['admin'], root)

    # Project 1: Almadar Digital Transformation.
    p1, p1_stages = create_project(
        'مشروع التحول الرقمي لعمليات المدار',
        partner=customers['almadar'], type_key='technical', unit=unit_digital, budget=185000.0, priority='high',
    )
    for seq, (goal, metric, target) in enumerate((
        ('أتمتة دورة المبيعات وعروض الأسعار بالكامل', 'نسبة الطلبات الإلكترونية', '100%'),
        ('تقليص زمن إصدار التقارير التنفيذية الأسبوعية', 'زمن إعداد التقرير', 'أقل من ساعة'),
        ('رفع رضا المستخدمين الداخليين بعد الإطلاق', 'مؤشر رضا المستخدمين', '90% فأكثر'),
    ), start=1):
        admin_env['liwan.project.objective'].create({
            'project_id': p1.id, 'sequence': seq * 10, 'goal': goal, 'metric': metric, 'target': target,
        })

    m1_1 = env['project.milestone'].with_company(root).create({
        'name': 'المرحلة الأولى: تحليل المتطلبات والمعمارية',
        'project_id': p1.id,
        'liwan_start_date': today - timedelta(days=28),
        'deadline': today - timedelta(days=5),
        'is_reached': True,
        'liwan_deliverables': [
            {'name': 'وثيقة تحليل الفجوات والإجراءات', 'done': True},
            {'name': 'مخطط التكامل السحابي المعتمد', 'done': True},
        ],
    })
    m1_2 = env['project.milestone'].with_company(root).create({
        'name': 'المرحلة الثانية: التطوير والتكامل التشغيلي',
        'project_id': p1.id,
        'liwan_start_date': today - timedelta(days=4),
        'deadline': today + timedelta(days=25),
        'liwan_deliverables': [
            {'name': 'وحدة التقارير الفورية للإدارة', 'done': False},
            {'name': 'ربط بوابة الفوترة والمشاريع', 'done': True},
        ],
    })
    m1_3 = env['project.milestone'].with_company(root).create({
        'name': 'المرحلة الثالثة: التدريب والإطلاق النهائي',
        'project_id': p1.id,
        'liwan_start_date': today + timedelta(days=26),
        'deadline': today + timedelta(days=55),
        'liwan_deliverables': [
            {'name': 'دليل التشغيل العربي لفريق المدار', 'done': False},
            {'name': 'محضر التسليم النهائي والتشغيل الحي', 'done': False},
        ],
    })

    Task = env['project.task'].with_company(root)
    for name, ms, start, end, stage_key, state, assignee_key in (
        ('توثيق رحلة العميل ومتطلبات التقارير', m1_1, today - timedelta(days=27), today - timedelta(days=15), 'done', '1_done', 'pmo_mgr'),
        ('اعتماد بنية قاعدة البيانات والصلاحيات', m1_1, today - timedelta(days=14), today - timedelta(days=6), 'done', '1_done', 'dev_eng'),
        ('تطوير لوحة مؤشرات الأداء التنفيذية', m1_2, today - timedelta(days=3), today + timedelta(days=10), 'progress', '01_in_progress', 'dev_eng'),
        ('اختبار تكامل عروض الأسعار مع العقود', m1_2, today + timedelta(days=4), today + timedelta(days=18), 'review', '01_in_progress', 'ops_lead'),
        ('تجهيز بيئة التدريب وبيانات الاختبار', m1_3, today + timedelta(days=27), today + timedelta(days=40), 'new', '01_in_progress', 'dev_eng'),
        ('تنفيذ جلسة التدريب لفريق الإدارة', m1_3, today + timedelta(days=41), today + timedelta(days=52), 'new', '01_in_progress', 'pmo_mgr'),
    ):
        Task.create({
            'name': name,
            'project_id': p1.id,
            'company_id': root.id,
            'milestone_id': ms.id,
            'stage_id': p1_stages[stage_key].id,
            'state': state,
            'liwan_planned_start': start,
            'date_deadline': riyadh_to_utc(end, 16),
            'user_ids': [Command.set([users[assignee_key].id])],
        })

    # Change Request on Project 1 raised by pmo_mgr, submitted and waiting for admin (sponsor).
    scope_cat = env['liwan.project.change.category'].with_company(root).search(
        [('company_id', '=', root.id), ('seed_key', '=', 'scope')], limit=1,
    )
    pmo_env = _user_env(env, users['pmo_mgr'], root)
    change = pmo_env['liwan.project.change'].create({
        'project_id': p1.id,
        'title': 'إضافة وحدة تكامل التقارير التنفيذية للوحة الإدارة',
        'description': 'إضافة 3 تقارير تنفيذية فورية مع تصدير PDF لمجلس الإدارة.',
        'reason': 'طلب العميل عرض مؤشرات الأداء الفورية ضمن المرحلة الأولى.',
        'category_id': scope_cat.id if scope_cat else False,
        'impact_schedule_days': 7,
        'impact_cost': 14000.0,
        'impact_scope': 'توسيع نطاق لوحة المتابعة بثلاثة تقارير ومؤشرات مقارنة.',
    })
    change._liwan_submit()

    # Project 2: Al-Nakheel Hospital Network Upgrade (includes 1 overdue task).
    p2, p2_stages = create_project(
        'مشروع تحديث البنية الشبكية — مستشفى النخيل',
        partner=customers['nakheel'], type_key='operational', unit=unit_ops, budget=95000.0, priority='critical',
    )
    for seq, (goal, metric, target) in enumerate((
        ('رفع جاهزية الشبكة اللاسلكية في جميع العيادات', 'نسبة التغطية والتوافر', '99.9%'),
        ('تحديث الخوادم المركزية دون توقف للخدمات الطبية', 'مدة التوقف المخطط', 'صفر دقيقة'),
    ), start=1):
        admin_env['liwan.project.objective'].create({
            'project_id': p2.id, 'sequence': seq * 10, 'goal': goal, 'metric': metric, 'target': target,
        })
    m2_1 = env['project.milestone'].with_company(root).create({
        'name': 'توريد وتركيب نقاط الوصول والخوادم',
        'project_id': p2.id,
        'liwan_start_date': today - timedelta(days=20),
        'deadline': today + timedelta(days=10),
        'liwan_deliverables': [{'name': 'محضر تركيب 20 نقطة وصول Wi-Fi 6E', 'done': False}],
    })
    m2_2 = env['project.milestone'].with_company(root).create({
        'name': 'اختبار الأحمال وتسليم التشغيل',
        'project_id': p2.id,
        'liwan_start_date': today + timedelta(days=11),
        'deadline': today + timedelta(days=45),
        'liwan_deliverables': [{'name': 'تقرير اختبار الأداء والأمان الشبكي', 'done': False}],
    })
    for name, ms, start, end, stage_key, state, assignee_key in (
        ('مسح التغطية اللاسلكية للأقسام الحرجة', m2_1, today - timedelta(days=19), today - timedelta(days=10), 'done', '1_done', 'ops_lead'),
        ('تركيب خادم النسخ الاحتياطي في غرفة البيانات', m2_1, today - timedelta(days=12), today - timedelta(days=2), 'progress', '01_in_progress', 'ops_lead'),
        ('ضبط سياسات العزل الشبكي والأمان', m2_1, today - timedelta(days=2), today + timedelta(days=8), 'progress', '01_in_progress', 'dev_eng'),
        ('اختبار التبديل التلقائي وتسليم الوثائق', m2_2, today + timedelta(days=12), today + timedelta(days=35), 'new', '01_in_progress', 'pmo_mgr'),
    ):
        Task.create({
            'name': name,
            'project_id': p2.id,
            'company_id': root.id,
            'milestone_id': ms.id,
            'stage_id': p2_stages[stage_key].id,
            'state': state,
            'liwan_planned_start': start,
            'date_deadline': riyadh_to_utc(end, 16),
            'user_ids': [Command.set([users[assignee_key].id])],
        })

    # Project 3: Unified Customer Portal Launch.
    p3, p3_stages = create_project(
        'مشروع إطلاق بوابة خدمة العملاء الموحدة',
        type_key='development', unit=unit_digital, budget=120000.0, priority='normal',
    )
    m3_1 = env['project.milestone'].with_company(root).create({
        'name': 'تصميم تجربة العميل وتوحيد التذاكر',
        'project_id': p3.id,
        'liwan_start_date': today - timedelta(days=15),
        'deadline': today + timedelta(days=15),
        'liwan_deliverables': [{'name': 'نماذج واجهة متابعة الطلبات والتذاكر', 'done': True}],
    })
    m3_2 = env['project.milestone'].with_company(root).create({
        'name': 'الإطلاق التجريبي وقياس الأداء',
        'project_id': p3.id,
        'liwan_start_date': today + timedelta(days=16),
        'deadline': today + timedelta(days=50),
        'liwan_deliverables': [{'name': 'تقرير الإطلاق التجريبي مع 5 عملاء', 'done': False}],
    })
    for name, ms, start, end, stage_key, state, assignee_key in (
        ('تصميم شاشة تتبع التذاكر والفواتير', m3_1, today - timedelta(days=14), today - timedelta(days=3), 'done', '1_done', 'dev_eng'),
        ('ربط تنبيهات البوابة مع مكتب الدعم الفني', m3_1, today - timedelta(days=1), today + timedelta(days=12), 'progress', '01_in_progress', 'ops_lead'),
        ('مراجعة جاهزية الإطلاق التجريبي', m3_2, today + timedelta(days=18), today + timedelta(days=40), 'new', '01_in_progress', 'pmo_mgr'),
    ):
        Task.create({
            'name': name,
            'project_id': p3.id,
            'company_id': root.id,
            'milestone_id': ms.id,
            'stage_id': p3_stages[stage_key].id,
            'state': state,
            'liwan_planned_start': start,
            'date_deadline': riyadh_to_utc(end, 16),
            'user_ids': [Command.set([users[assignee_key].id])],
        })


def _step_personal_tasks(env, root, admin, today):
    # Must run as `admin` (NOT SUPERUSER_ID): liwan_tasks excludes create_uid == base.user_root.
    admin_env = _user_env(env, admin, root)
    service = admin_env['liwan.my.task.service']
    specs = (
        ('مراجعة العرض الفني لمشروع أفق قبل الاجتماع', today + timedelta(days=1), 'high', False),
        ('اعتماد خطة التوظيف للربع القادم مع الموارد البشرية', today + timedelta(days=3), 'normal', False),
        ('متابعة تحصيل الفاتورة المتبقية لشركة السديم', today - timedelta(days=1), 'high', False),
        ('إعداد ملخص الأداء الشهري لمجلس الإدارة', today - timedelta(days=3), 'normal', True),
    )
    for name, due_day, priority, mark_done in specs:
        task = service._create_task({
            'name': name,
            'date_deadline': riyadh_to_utc(due_day, 15).strftime('%Y-%m-%dT%H:%M:%SZ'),
            'priority': priority,
            'assignees': [admin.id],
        })
        if mark_done:
            service._transition(task, 'done')


def _step_hr(env, root, users, today):
    sa = env.ref('base.sa')
    departments = {}
    for dept_key, dept_name, _head_key in DEMO_DEPARTMENTS:
        departments[dept_key] = env['hr.department'].with_company(root).create({
            'name': dept_name, 'company_id': root.id,
        })

    employees = {}
    Employee = env['hr.employee'].with_company(root)
    for spec in DEMO_USERS:
        user = users[spec['key']]
        hire_date = today - timedelta(days=spec['hire_days_ago'])
        emp_vals = {
            'name': spec['name'],
            'company_id': root.id,
            'department_id': departments[spec['department']].id,
            'job_title': spec['job_title'],
            'work_email': spec['login'],
            'work_phone': spec['mobile'],
            'country_id': sa.id,
            'active': True,
        }
        emp = Employee.with_context(active_test=False).search([
            ('user_id', '=', user.id), ('company_id', '=', root.id),
        ], limit=1)
        if emp:
            emp.write(emp_vals)
        else:
            emp = Employee.create({**emp_vals, 'user_id': user.id})
        emp.version_id.write({'contract_date_start': hire_date, 'country_id': sa.id})
        employees[spec['key']] = emp

    for spec in DEMO_USERS:
        if spec['manager_key']:
            employees[spec['key']].write({'parent_id': employees[spec['manager_key']].id})
    for dept_key, _dept_name, head_key in DEMO_DEPARTMENTS:
        departments[dept_key].write({'manager_id': employees[head_key].id})

    for spec in DEMO_USERS:
        bank = env.ref(spec['bank_xmlid'], raise_if_not_found=False)
        basic = spec['basic_wage']
        env['liwan.hr.compensation'].with_company(root).create({
            'employee_id': employees[spec['key']].id,
            'basic_wage': basic,
            'housing_allowance': round(basic * 0.25, 2),
            'transport_allowance': round(basic * 0.10, 2),
            'other_allowance': 0.0,
            'iban': spec['iban'],
            'bank_id': bank.id if bank else False,
            'gosi_registration_date': today - timedelta(days=spec['hire_days_ago']),
            'relationship_type': 'employee',
        })

    env['liwan.hr.payroll.settings']._liwan_save(root, {})

    # Annual leave allocations + 1 approved leave + 1 pending leave.
    annual = env.ref('hr_holidays.leave_type_paid_time_off')
    year_start = date(today.year, 1, 1)
    for emp in employees.values():
        alloc = env['hr.leave.allocation'].with_company(root).create({
            'employee_id': emp.id,
            'holiday_status_id': annual.id,
            'number_of_days': 21,
            'date_from': year_start,
        })
        alloc.action_approve()

    leave_1_start = next_saudi_workday(today, 10)
    leave_1_end = next_saudi_workday(leave_1_start, 2)
    leave_approved = env['hr.leave'].with_company(root).create({
        'employee_id': employees['dev_eng'].id,
        'holiday_status_id': annual.id,
        'request_date_from': leave_1_start,
        'request_date_to': leave_1_end,
        'name': 'إجازة سنوية عائلية',
    })
    leave_approved.action_approve()

    leave_2_start = next_saudi_workday(today, 18)
    leave_2_end = next_saudi_workday(leave_2_start, 2)
    env['hr.leave'].with_company(root).create({
        'employee_id': employees['support_agent'].id,
        'holiday_status_id': annual.id,
        'request_date_from': leave_2_start,
        'request_date_to': leave_2_end,
        'name': 'طلب إجازة سنوية قصيرة',
    })

    # Last month's approved Saudi payroll run (run as SUPERUSER_ID so no self-approval blocker).
    last_month_start = (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    payroll_run = env['hr.payslip.run'].with_company(root)._liwan_create_month(last_month_start)
    payroll_run._liwan_compute()
    payroll_run._liwan_approve()

    # Expense settings + submitted out-of-pocket expense claim by sales_mgr awaiting admin review.
    expense_settings = env['liwan.hr.expense.settings'].search([('company_id', '=', root.id)], limit=1)
    if not expense_settings:
        expense_settings = env['liwan.hr.expense.settings'].create({'company_id': root.id})
    expense_vals = {'claim_approval': 'manager', 'receipt_required': 'off', 'custody': 'on'}
    if 'journal_id' in expense_settings._fields:
        accounts = env['account.account'].with_company(root).search([('company_ids', 'in', root.ids)])
        general_journal = env['account.journal'].with_company(root).search(
            [('company_id', '=', root.id), ('type', '=', 'general')], limit=1,
        )
        expense_vals.update({
            'journal_id': general_journal.id,
            'employee_payable_account_id': accounts.filtered(lambda a: a.account_type == 'liability_payable')[:1].id,
            'custody_account_id': accounts.filtered(lambda a: a.account_type == 'asset_receivable')[:1].id,
        })
        env['liwan.hr.expense.category'].with_company(root).search([('company_id', '=', root.id)]).write({
            'account_id': accounts.filtered(lambda a: a.account_type == 'expense')[:1].id,
        })
    expense_settings.write(expense_vals)

    categories = env['liwan.hr.expense.category'].with_company(root).search([('company_id', '=', root.id)], order='id')
    travel_cat = categories.filtered(lambda c: c.code in ('travel', 'transport'))[:1] or categories[:1]
    meals_cat = categories.filtered(lambda c: c.code == 'meals')[:1] or categories[:1]
    sales_env = _user_env(env, users['sales_mgr'], root)
    claim = sales_env['liwan.hr.expense.claim'].action_create({
        'employee_id': employees['sales_mgr'].id,
        'date': today - timedelta(days=2),
        'funding': 'out_of_pocket',
        'lines': [
            {
                'date': today - timedelta(days=3),
                'category_id': travel_cat.id,
                'description': 'تذاكر طيران وإقامة زيارة عميل جدة',
                'merchant': 'الخطوط السعودية',
                'amount': 1450.0,
            },
            {
                'date': today - timedelta(days=2),
                'category_id': meals_cat.id,
                'description': 'ضيافة اجتماع العمل مع العميل في جدة',
                'merchant': 'مطعم الروضة',
                'amount': 400.0,
            },
        ],
    })
    claim.action_submit(claim.revision)
    return employees


def _step_helpdesk(env, root, customers, users):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    team = env['helpdesk.ticket.team'].with_company(root).search(
        [('company_id', '=', root.id)], order='id', limit=1,
    )
    if not team:
        team = env['helpdesk.ticket.team'].with_company(root).create({
            'name': 'الدعم الفني', 'company_id': root.id,
        })
    team.write({
        'user_id': users['ops_lead'].id,
        'user_ids': [Command.set([users['admin'].id, users['ops_lead'].id, users['support_agent'].id])],
    })

    stages = env['helpdesk.ticket.stage'].with_company(root).search(
        [('company_id', '=', root.id), ('active', '=', True)], order='sequence, id',
    )
    open_stages = stages.filtered(lambda s: not s.closed)
    closed_stage = stages.filtered('closed')[:1] or stages[-1:]
    stage_new = open_stages[0:1]
    stage_progress = open_stages[1:2] or stage_new
    stage_waiting = open_stages[2:3] or stage_progress

    Ticket = env['helpdesk.ticket'].with_company(root)
    specs = (
        ('تعذر تسجيل الدخول الموحّد من فرع جدة', '3', stage_progress, users['support_agent'], customers['alsadeem'], None,
         'أبلغ فريق فرع جدة عن رسالة خطأ عند تبديل الشركة النشطة في الجلسة.'),
        ('طلب توسعة سعة التخزين السحابي لمستشفى النخيل', '2', stage_new, None, customers['nakheel'], None,
         'طلب إضافة سعة تخزينية لأرشفة تقارير البنية الشبكية.'),
        ('استفسار حول تصدير تقارير ضريبة القيمة المضافة', '1', stage_waiting, users['support_agent'], customers['almadar'], None,
         'تم إرسال شرح خطوات تصدير الإقرار الضريبي بانتظار تأكيد المحاسب.'),
        ('إعداد صلاحيات فريق المبيعات الجديد', '1', stage_progress, users['ops_lead'], None, users['sales_mgr'],
         'طلب داخلي لإعداد أدوار موظفي المبيعات الجدد في فرع الرياض.'),
        ('تحديث شهادة الأمان لنقطة الوصول الشبكية', '1', closed_stage, users['ops_lead'], customers['rawafed'], None,
         'تم تحديث الشهادة والتحقق من استقرار الاتصال بنجاح.'),
    )
    for name, priority, stage, assignee, partner, requester, description in specs:
        vals = {
            'name': name,
            'description': f'<p>{description}</p>',
            'company_id': root.id,
            'team_id': team.id,
            'stage_id': stage.id,
            'priority': priority,
            'user_id': assignee.id if assignee else False,
            'partner_id': partner.id if partner else False,
        }
        if requester:
            vals['liwan_requester_user_id'] = requester.id
        Ticket.create(vals)


def _step_documents(env, root, admin):
    env['liwan.document']._liwan_bootstrap_libraries()
    # Installing the shared sample files is an operator operation; visitors cannot publish or upload files.
    Document = env['liwan.document'].with_company(root)
    Files = env['liwan.document.files'].with_company(root)
    for spec in DEMO_DOCUMENTS:
        doc = Document.create({'name': spec['title'], 'body': spec['body']})
        doc._liwan_set_access('company', [{'user_id': admin.id, 'access': 'editor'}], doc.revision)
        encoded = base64.b64encode(spec['content'].encode('utf-8')).decode('ascii')
        Files._liwan_upload(doc, {'name': spec['filename'], 'data': encoded}, doc.revision)


def _step_operations(env, root, users):
    Process = env['liwan.operation.process']
    proc_assets = Process._operations_seed(
        root,
        {
            'name': 'طلب شراء أصول ومعدات تقنية',
            'description': 'مسار اعتماد شراء الأجهزة والتراخيص التقنية للفرق.',
            'execution_kind': 'approval',
            'purpose': 'work',
        },
        [
            {'name': 'مراجعة الإدارة المالية', 'reviewer_ids': [users['fin_mgr'].id]},
            {'name': 'اعتماد الإدارة التنفيذية', 'reviewer_ids': [users['admin'].id]},
        ],
    )
    proc_advance = Process._operations_seed(
        root,
        {
            'name': 'طلب صرف عهدة أو سلفة تشغيلية',
            'description': 'مسار اعتماد السلف والعهد التشغيلية للموظفين.',
            'execution_kind': 'approval',
            'purpose': 'employee',
        },
        [
            {'name': 'مراجعة الموارد البشرية', 'reviewer_ids': [users['hr_mgr'].id]},
            {'name': 'اعتماد الإدارة التنفيذية', 'reviewer_ids': [users['admin'].id]},
        ],
    )

    def as_user(user_key):
        return _user_env(env, users[user_key], root)

    # Request 1: pending directly on `admin` at Stage 2 (Stage 1 already approved by fin_mgr).
    req1 = as_user('ops_lead')['liwan.operation.request'].create({
        'name': 'شراء 3 شاشات عرض لغرفة الاجتماعات — 4,800 ر.س',
        'description': 'تجهيز قاعة الاجتماعات الرئيسية في الرياض بشاشات عرض عالية الدقة.',
        'process_id': proc_assets.id,
    })
    req1.action_submit(req1.revision)
    req1_fin = as_user('fin_mgr')['liwan.operation.request'].browse(req1.id)
    req1_fin.action_approve(req1_fin.revision, 'معتمد ضمن بند تجهيزات المكاتب للربع الحالي.')

    # Request 2: fully approved (done).
    req2 = as_user('pmo_mgr')['liwan.operation.request'].create({
        'name': 'تمديد اشتراك أدوات التصميم لفريق المشروع — 2,200 ر.س',
        'description': 'تمديد رخص أدوات التصميم والتحليل لمدة ستة أشهر.',
        'process_id': proc_assets.id,
    })
    req2.action_submit(req2.revision)
    req2_fin = as_user('fin_mgr')['liwan.operation.request'].browse(req2.id)
    req2_fin.action_approve(req2_fin.revision, 'موافق ماليًا.')
    req2_admin = as_user('admin')['liwan.operation.request'].browse(req2.id)
    req2_admin.action_approve(req2_admin.revision, 'معتمد للتنفيذ.')

    # Request 3: draft request by dev_eng.
    as_user('dev_eng')['liwan.operation.request'].create({
        'name': 'طلب سلفة تشغيلية لتجهيز بيئة الاختبار',
        'description': 'تغطية مستلزمات اختبار نقاط الوصول الشبكية في الموقع.',
        'process_id': proc_advance.id,
    })


def _step_meetings(env, root, users, today):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    Meeting = env['liwan.meeting.minute'].with_company(root)
    Resolution = env['liwan.meeting.resolution'].with_company(root)

    past_day = prev_saudi_workday(today, 5)
    m1 = Meeting.create({
        'name': 'اجتماع المراجعة الأسبوعية للمشاريع والمبيعات',
        'company_id': root.id,
        'meeting_date': past_day,
        'start_datetime': riyadh_to_utc(past_day, 10),
        'end_datetime': riyadh_to_utc(past_day, 11),
        'location': 'قاعة الاجتماعات الرئيسية — الرياض',
        'organizer_id': users['pmo_mgr'].id,
        'secretary_id': users['admin'].id,
        'attendee_ids': [Command.set([users['sales_mgr'].id, users['fin_mgr'].id, users['ops_lead'].id])],
        'agenda': '<p>1. مراجعة تقدم مشروع المدار ومستشفى النخيل.<br/>2. متابعة الفرص البيعية المفتوحة والتحصيل.</p>',
        'minutes': '<p>تم استعراض نسب الإنجاز ومناقشة طلب التغيير لمشروع المدار مع الاتفاق على أولويات التحصيل.</p>',
    })
    m1.action_confirm()
    res1 = Resolution.create({
        'meeting_id': m1.id,
        'name': 'إرسال العرض المحدّث لمستشفى النخيل التخصصي',
        'responsible_id': users['sales_mgr'].id,
        'deadline': today - timedelta(days=1),
        'priority': '1',
    })
    res1.write({'state': 'done', 'result': '<p>تم إرسال العرض واعتماد الجدول الزمني المبدئي.</p>'})
    Resolution.create({
        'meeting_id': m1.id,
        'name': 'اعتماد طلب التغيير لمشروع التحول الرقمي لعمليات المدار',
        'responsible_id': users['admin'].id,
        'deadline': today + timedelta(days=4),
        'priority': '2',
    })
    m1.action_done()

    day2 = next_saudi_workday(today, 2)
    m2 = Meeting.create({
        'name': 'لجنة اعتماد ميزانية الربع القادم',
        'company_id': root.id,
        'meeting_date': day2,
        'start_datetime': riyadh_to_utc(day2, 10),
        'end_datetime': riyadh_to_utc(day2, 11),
        'location': 'قاعة الاجتماعات الرئيسية — الرياض',
        'organizer_id': users['pmo_mgr'].id,
        'secretary_id': users['admin'].id,
        'attendee_ids': [Command.set([users['fin_mgr'].id, users['hr_mgr'].id])],
        'agenda': '<p>مراجعة الميزانية التقديرية مقارنة بالمنصرف الفعلي وتوزيع بنود الربع القادم.</p>',
    })
    m2.action_confirm()

    day3 = next_saudi_workday(today, 4)
    m3 = Meeting.create({
        'name': 'اجتماع متابعة إطلاق بوابة خدمة العملاء',
        'company_id': root.id,
        'meeting_date': day3,
        'start_datetime': riyadh_to_utc(day3, 14),
        'end_datetime': riyadh_to_utc(day3, 15),
        'location': 'اجتماع مرئي — فرع الرياض وجدة',
        'organizer_id': users['pmo_mgr'].id,
        'secretary_id': users['admin'].id,
        'attendee_ids': [Command.set([users['ops_lead'].id, users['dev_eng'].id, users['support_agent'].id])],
        'agenda': '<p>استعراض جاهزية الربط مع مكتب الدعم الفني وقائمة عملاء الإطلاق التجريبي.</p>',
    })
    m3.action_confirm()


def _step_appointments(env, root, customers, today):
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    # Sunday ('6') through Thursday ('3'), 08:00-17:00 Asia/Riyadh.
    saudi_days = (('6', 'الأحد'), ('0', 'الاثنين'), ('1', 'الثلاثاء'), ('2', 'الأربعاء'), ('3', 'الخميس'))
    calendar = env['resource.calendar'].with_company(root).create({
        'name': 'دوام الرياض — الأحد إلى الخميس',
        'tz': DEMO_TIMEZONE,
        'company_id': root.id,
        'attendance_ids': [Command.create({
            'name': label, 'dayofweek': dow, 'hour_from': 8.0, 'hour_to': 17.0,
        }) for dow, label in saudi_days],
    })

    res_room = env['resource.resource'].with_company(root).create({
        'name': 'قاعة الاجتماعات الرئيسية — الرياض', 'company_id': root.id, 'calendar_id': calendar.id,
    })
    res_advisor = env['resource.resource'].with_company(root).create({
        'name': 'م. خالد الشمري — استشارات', 'company_id': root.id, 'calendar_id': calendar.id,
    })

    comb_room = env['resource.booking.combination'].with_company(root).create({
        'company_id': root.id, 'resource_ids': [Command.set(res_room.ids)],
    })
    comb_advisor = env['resource.booking.combination'].with_company(root).create({
        'company_id': root.id, 'resource_ids': [Command.set(res_advisor.ids)],
    })

    type_consult = env['resource.booking.type'].with_company(root).create({
        'name': 'جلسة استشارة تقنية (60 دقيقة)',
        'company_id': root.id,
        'duration': 1.0,
        'resource_calendar_id': calendar.id,
        'combination_rel_ids': [Command.create({'combination_id': comb_room.id})],
    })
    type_demo = env['resource.booking.type'].with_company(root).create({
        'name': 'عرض تجريبي للحلول (30 دقيقة)',
        'company_id': root.id,
        'duration': 0.5,
        'resource_calendar_id': calendar.id,
        'combination_rel_ids': [Command.create({'combination_id': comb_advisor.id})],
    })

    Booking = env['resource.booking'].with_company(root)
    b1 = Booking.create({
        'type_id': type_consult.id,
        'combination_id': comb_room.id,
        'partner_ids': [Command.set(customers['almadar'].ids)],
        'start': riyadh_to_utc(next_saudi_workday(today, 1), 11),
        'duration': 1.0,
    })
    b1.action_confirm()

    b2 = Booking.create({
        'type_id': type_demo.id,
        'combination_id': comb_advisor.id,
        'partner_ids': [Command.set(customers['future_academy'].ids)],
        'start': riyadh_to_utc(next_saudi_workday(today, 3), 13, 30),
        'duration': 0.5,
    })
    b2.action_confirm()

    b3 = Booking.create({
        'type_id': type_consult.id,
        'combination_id': comb_room.id,
        'partner_ids': [Command.set(customers['nakheel'].ids)],
        'start': riyadh_to_utc(prev_saudi_workday(today, 4), 10),
        'duration': 1.0,
    })
    b3.action_confirm()
    b3.write({'liwan_attendance': 'done'})


def _step_chat_and_ai(env, root, users):
    from odoo import fields  # noqa: PLC0415 -- odoo exists only in odoo shell

    from odoo.addons.liwan_ai.models.consent_text import (  # noqa: PLC0415 -- odoo exists only in odoo shell
        CONSENT_TEXT_HASH,
        CONSENT_VERSION,
    )

    def chat_as(user_key):
        return _user_env(env, users[user_key], root)['liwan.chat.service']

    admin_chat = chat_as('admin')
    ch_exec = admin_chat._liwan_create_channel(
        user_ids=[users[k].id for k in ('pmo_mgr', 'hr_mgr', 'fin_mgr', 'sales_mgr', 'ops_lead')],
        name='فريق القيادة والتشغيل',
        channel_type='group',
    )
    ch_proj = admin_chat._liwan_create_channel(
        user_ids=[users[k].id for k in ('pmo_mgr', 'dev_eng', 'ops_lead')],
        name='مشاريع التحول الرقمي',
        channel_type='group',
    )
    ch_dm = admin_chat._liwan_create_channel(user_ids=[users['pmo_mgr'].id], channel_type='direct')

    for channel, messages in (
        (ch_exec, (
            ('admin', 'مرحبًا بالفريق، أرجو تحديث مؤشرات المشاريع والفوترة قبل اجتماع اللجنة القادم.'),
            ('fin_mgr', 'تم اعتماد مسير رواتب الشهر الماضي وتحديث الميزانية التقديرية وتحصيل فاتورتين.'),
            ('sales_mgr', 'لدينا فرصتان متقدمتان هذا الأسبوع بقيمة تتجاوز 125 ألف ريال في المبيعات.'),
        )),
        (ch_proj, (
            ('pmo_mgr', 'تم رفع طلب تغيير إضافة تقارير لوحة الإدارة لمشروع المدار بانتظار اعتماد الراعي.'),
            ('dev_eng', 'انتهينا من تكامل البيانات الأولي وجاري اختبار لوحة مؤشرات الأداء التنفيذية.'),
        )),
        (ch_dm, (
            ('pmo_mgr', 'أ. طارق، طلب التغيير لمشروع المدار جاهز لمراجعتك واعتمادك في صفحة المشروع.'),
            ('admin', 'شكرًا سارة، سأراجعه اليوم مع ملخص الأثر الزمني والمالي.'),
        )),
    ):
        for author_key, body in messages:
            chat_as(author_key)._liwan_post_message(channel, body=body)

    ai_settings = env.ref('liwan_ai.ai_settings')
    ai_settings.write(DEMO_AI_SETTINGS)
    if not env['liwan.ai.consent']._liwan_valid():
        env['liwan.ai.consent'].create({
            'user_id': users['admin'].id,
            'signed_at': fields.Datetime.now(),
            'text_version': CONSENT_VERSION,
            'text_hash': CONSENT_TEXT_HASH,
        })


def _step_inbox(env, root, customers, users):
    """One WhatsApp channel on a connection with no secret, neither of them connected, its conversations and reports.

    The replies are the admin's and already `read`, so an answered customer is not shown as waiting and nothing waits in
    the outbox.
    """
    from odoo import fields  # noqa: PLC0415 -- odoo exists only in odoo shell

    from odoo.addons.liwan_inbox.models.report_day import (  # noqa: PLC0415 -- odoo exists only in odoo shell
        NIGHTLY_DAYS,
    )

    connection = env['liwan.integration.connection'].create({
        'company_id': root.id, 'provider': 'meta', 'external_id': DEMO_WHATSAPP_ACCOUNT_ID,
        'label': 'واتساب الأعمال — الروابي',
    })
    channel = env['liwan.inbox.channel'].create({
        'owner_company_id': root.id, 'name': 'واتساب خدمة العملاء', 'connection_id': connection.id,
        'phone_number_id': DEMO_WHATSAPP_NUMBER_ID,
    })
    specs = {spec['key']: spec for spec in DEMO_CUSTOMERS}
    now = fields.Datetime.now()
    for customer_key, messages in DEMO_CONVERSATIONS:
        person = specs[customer_key].get('contact', specs[customer_key])
        contact = env['liwan.inbox.contact'].create({
            'company_id': root.id, 'name': person['name'], 'phone': person['phone'],
            'partner_id': customers[customer_key].id,
        })
        identity = env['liwan.inbox.contact.identity'].create({
            'company_id': root.id, 'contact_id': contact.id, 'channel_kind': 'whatsapp',
            'address': person['phone'].lstrip('+'),
        })
        conversation = env['liwan.inbox.conversation'].create({
            'company_id': root.id, 'channel_id': channel.id, 'contact_id': contact.id, 'identity_id': identity.id,
            'assignee_id': users['admin'].id,
        })
        # Opened before the messages: the admin's reply stamps the first response only on an existing cycle.
        first_inbound = max(minutes_ago for direction, minutes_ago, _body in messages if direction == 'in')
        env['liwan.inbox.conversation.cycle']._liwan_open_for(conversation, now - timedelta(minutes=first_inbound))
        env['liwan.inbox.message'].create([{
            'company_id': root.id,
            'conversation_id': conversation.id,
            'direction': direction,
            'body': body,
            'date': now - timedelta(minutes=minutes_ago),
            'author_id': users['admin'].id if direction == 'out' else False,
            'delivery_state': 'received' if direction == 'in' else 'read',
        } for direction, minutes_ago, body in messages])
    env['liwan.inbox.report.build']._liwan_rebuild_recent(root, NIGHTLY_DAYS)


def _step_ivr(env, root, queue, extension):
    """A saved, never activated IVR draft with one menu and a silent greeting."""
    audio = io.BytesIO()
    with wave.open(audio, 'wb') as greeting:
        greeting.setparams((1, 2, 8000, 8000, 'NONE', 'not compressed'))
        greeting.writeframes(bytes(16000))
    prompt = env['liwan.telephony.prompt'].with_company(root)._liwan_upload(
        'رسالة الترحيب', 'welcome.wav', base64.b64encode(audio.getvalue()).decode('ascii'),
    )
    to_queue = {'type': 'queue', 'queueId': queue.id}
    env['liwan.telephony.ivr'].with_company(root)._liwan_current(create=True)._liwan_save(0, {
        'menus': [{
            'key': 'main',
            'name': 'القائمة الرئيسية',
            'promptId': prompt.id,
            'timeoutSeconds': 8,
            'attempts': 2,
            'options': [
                {'digit': '1', 'destination': to_queue},
                {'digit': '2', 'destination': {'type': 'extension', 'extensionId': extension.id}},
            ],
            'fallback': to_queue,
        }],
        'bindings': [],
        'closedPromptId': None,
    })


def _step_telephony(env, root, customers, users, today):
    """A line, the extensions, a queue, an IVR and past calls without a recording; no phone system is named."""
    from odoo import Command  # noqa: PLC0415 -- odoo exists only in odoo shell

    Extension = env['liwan.telephony.extension'].with_company(root)
    extensions = {
        user_key: Extension.create({'company_id': root.id, 'number': number, 'user_id': users[user_key].id})
        for number, user_key in DEMO_EXTENSIONS
    }
    queue = env['liwan.telephony.queue'].with_company(root).create({
        'company_id': root.id,
        'name': 'خدمة العملاء',
        'number': DEMO_QUEUE_NUMBER,
        'member_ids': [
            Command.create({'extension_id': extension.id, 'position': position})
            for position, extension in enumerate(extensions.values(), start=1)
        ],
    })
    line = env['liwan.telephony.line'].with_company(root).create({
        'company_id': root.id,
        'name': 'خط الرياض الرئيسي',
        'kind': 'sip_trunk',
        'auth_method': 'ip',
        'provider_host': 'sip.alrawabi.example.com',
        'number_ids': [Command.create({'number': DEMO_LINE_NUMBER, 'destination_type': 'queue', 'queue_id': queue.id})],
    })
    _step_ivr(env, root, queue, extensions['admin'])

    specs = {spec['key']: spec for spec in DEMO_CUSTOMERS}
    for index, (customer_key, direction, state, user_key, days_ago, hour, wait, talk) in enumerate(DEMO_CALLS, start=1):
        started = riyadh_to_utc(prev_saudi_workday(today, days_ago), hour)
        answered = state == 'ended'
        vals = {
            'company_id': root.id,
            'linkedid': f'demo-call-{index}',
            'direction': direction,
            'state': state,
            'remote_number': specs[customer_key].get('contact', specs[customer_key])['phone'],
            'partner_id': customers[customer_key].id,
            'user_id': users[user_key].id,
            'extension_id': extensions[user_key].id,
            'extension_number': extensions[user_key].number,
            'line_id': line.id,
            'started_at': started,
            'answered_at': started + timedelta(seconds=wait) if answered else False,
            'ended_at': started + timedelta(seconds=wait + talk),
        }
        if direction == 'in':
            vals.update({
                'queue_id': queue.id,
                'wait_seconds': wait,
                'queue_outcome': 'answered' if answered else 'abandoned',
                'abandoned': not answered,
            })
        env['liwan.telephony.call'].create(vals)


def _verify_read_only_applications(env, admin):
    """The four outward applications are readable, never writable, connected to nothing and have nothing to send."""
    entitlement = env['liwan.entitlement.service']
    readable = entitlement._liwan_readable_features()
    writable = entitlement._liwan_writable_features()
    for key in DEMO_READ_ONLY_KEYS:
        assert key in readable and key not in writable, f'{key} must be readable and not writable'
    assert entitlement.get('inbox.channels') == env['liwan.inbox.channel'].search_count([])
    assert entitlement.get('telephony.extensions') == env['liwan.telephony.extension'].search_count([])
    assert entitlement.get('inbox.messages_out') == 0
    assert entitlement.get('inbox.campaign_recipients') == 0

    capabilities = env['liwan.access.service']._liwan_capability_keys(admin, company=admin.company_id)
    assert {'inbox.conversations.read', 'telephony.use', 'telephony.calls.read_all', 'integrations.read', 'payments.orders.read'} <= capabilities

    for model in ('liwan.inbox.channel', 'liwan.integration.connection'):
        assert not env[model].search_count([('state', '=', 'connected')]), f'a {model} is connected'
    assert not env['liwan.integration.secret'].search_count([]), 'a provider secret is stored'
    assert not env['payment.provider'].search_count([('state', '!=', 'disabled')]), 'a payment provider is enabled'
    assert not env['liwan.inbox.message'].search_count([('delivery_state', '=', 'queued')]), 'an inbox message is queued'
    for conversation in env['liwan.inbox.conversation'].search([]):
        if conversation.message_ids.sorted('date')[-1].direction == 'out':
            assert not conversation.waiting_since, f'answered conversation {conversation.id} shows a waiting customer'
    assert not env['liwan.integration.message'].search_count([('state', '=', 'queued')]), 'a message is queued'
    assert not env['liwan.telephony.call'].search_count([('recording_state', '!=', 'none')]), 'a call has a recording'


def _verify_seeded_state(env, profile, admin, *, initial_base_url=None):
    entitlement = env['liwan.entitlement.service']

    assert profile.commercial_mode == 'saas', f'expected saas, got {profile.commercial_mode!r}'
    assert profile.entitlement_source == 'control_plane', f'expected control_plane, got {profile.entitlement_source!r}'
    assert entitlement._liwan_effective_state() == 'active', f'unexpected state {entitlement._liwan_effective_state()!r}'
    assert profile.is_demo is True, 'profile.is_demo must be True'
    assert not profile.demo_expires_at, 'profile.demo_expires_at must be empty in golden template'
    assert not profile.support_access_enabled, 'vendor support access must stay closed in the demo template'
    assert entitlement._liwan_external_comms_allowed() is False, 'external comms must be blocked in demo'
    assert entitlement._liwan_may_act_outward() is False, 'outward actions must be blocked in demo'

    assert admin == env.ref('liwan_platform.demo_visitor')
    assert admin.id not in (1, env.ref('base.user_admin').id)
    for group in ('base.group_system', 'base.group_erp_manager', 'liwan_core.group_vendor_support'):
        assert not admin.has_group(group), f'visitor must not hold {group}'
    assert admin.active and not admin.share
    assert not admin.has_group('liwan_core.group_vendor_support'), 'visitor must not hold vendor support group'
    assert admin.id not in entitlement._liwan_excluded_user_ids()
    seat_count = entitlement._liwan_count_users()
    seat_limit = entitlement._liwan_limit_value('users.limit')
    assert seat_count == len(DEMO_USERS) and (seat_limit is None or seat_count <= seat_limit), (
        f'unexpected seat count {seat_count} / limit {seat_limit}'
    )

    counts = {
        'companies': env['res.company'].search_count([]),
        'users': seat_count,
        'parties': env['res.partner'].search_count([('liwan_party', '=', True)]),
        'products': env['product.template'].search_count([('liwan_product', '=', True)]),
        'stock_quants': env['stock.quant'].search_count([('quantity', '>', 0), ('location_id.usage', '=', 'internal')]),
        'stock_pickings': env['stock.picking'].search_count([]),
        'purchase_orders': env['purchase.order'].search_count([]),
        'posted_moves': env['account.move'].search_count([
            ('state', '=', 'posted'), ('move_type', 'in', ('out_invoice', 'in_invoice')),
        ]),
        'payments': env['account.payment'].search_count([]),
        'budgets': env['mis.budget.by.account'].search_count([]),
        'sale_orders': env['sale.order'].search_count([('liwan_staff_document', '=', True)]),
        'crm_leads': env['crm.lead'].search_count([]),
        'projects': env['project.project'].search_count([]),
        'milestones': env['project.milestone'].search_count([]),
        'project_changes': env['liwan.project.change'].search_count([]),
        'personal_tasks': env['project.task'].search_count([
            ('project_id', '=', False), ('create_uid', '=', admin.id),
        ]),
        'employees': env['hr.employee'].search_count([]),
        'compensations': env['liwan.hr.compensation'].search_count([]),
        'leaves': env['hr.leave'].search_count([]),
        'payslip_runs': env['hr.payslip.run'].search_count([]),
        'expense_claims': env['liwan.hr.expense.claim'].search_count([]),
        'helpdesk_tickets': env['helpdesk.ticket'].search_count([]),
        'documents': env['liwan.document'].search_count([]),
        'operation_processes': env['liwan.operation.process'].search_count([('state', '=', 'published')]),
        'operation_requests': env['liwan.operation.request'].search_count([]),
        'meetings': env['liwan.meeting.minute'].search_count([]),
        'meeting_resolutions': env['liwan.meeting.resolution'].search_count([]),
        'appointments': env['resource.booking'].search_count([]),
        'chat_channels': env['discuss.channel'].search_count([]),
        'integration_connections': env['liwan.integration.connection'].search_count([]),
        'inbox_channels': env['liwan.inbox.channel'].search_count([]),
        'inbox_conversations': env['liwan.inbox.conversation'].search_count([]),
        'inbox_messages': env['liwan.inbox.message'].search_count([]),
        'inbox_cycles': env['liwan.inbox.conversation.cycle'].search_count([]),
        'telephony_lines': env['liwan.telephony.line'].search_count([]),
        'telephony_extensions': env['liwan.telephony.extension'].search_count([]),
        'telephony_queues': env['liwan.telephony.queue'].search_count([]),
        'telephony_ivr_menus': env['liwan.telephony.ivr.menu'].search_count([]),
        'telephony_calls': env['liwan.telephony.call'].search_count([]),
        'inbox_report_days': env['liwan.inbox.report.day'].search_count([]),
    }
    for key, minimum in EXPECTED_MINIMUM_COUNTS.items():
        assert counts[key] >= minimum, f'seeded {key}={counts[key]} is below minimum {minimum}'

    # Zero outward residue & template sealing hygiene.
    leftover_mails = env['mail.mail'].search([])
    assert not leftover_mails, (
        f'leftover mail.mail rows found after demo seed: '
        f'{[(m.model, m.res_id, m.state, m.subject) for m in leftover_mails[:10]]}'
    )
    assert env['account.edi.document'].search_count([]) == 0, 'leftover account.edi.document rows found after demo seed'
    params = env['ir.config_parameter']
    for key in FORBIDDEN_PARAM_KEYS:
        assert not params.get_param(key), f'{key} must not be set in demo template'
    if initial_base_url is not None:
        assert params.get_param('web.base.url') == initial_base_url, (
            'web.base.url must not be mutated during demo seeding'
        )

    # AI caps and consent verification.
    for key, expected in DEMO_AI_CAPS.items():
        if isinstance(expected, bool):
            assert entitlement._liwan_feature_read(key) is expected, f'unexpected AI feature {key}'
        else:
            assert entitlement.get(key) == expected, f'unexpected AI cap {key}: {entitlement.get(key)!r} != {expected!r}'
    assert env['liwan.ai.consent']._liwan_valid(), 'valid AI consent must be pre-signed'
    _verify_read_only_applications(env, admin)
    return counts


def seed_demo(env) -> dict[str, int]:
    """Populate a fresh demo template database and verify every invariant before returning counts."""
    from odoo import fields  # noqa: PLC0415 -- odoo exists only in odoo shell

    validate_target_database(env.cr.dbname)
    senv = _seed_context(env)
    initial_base_url = senv['ir.config_parameter'].get_param('web.base.url')

    profile, features = _step_policy(senv)
    root, branch = _step_companies(senv, profile)
    users = _step_users(senv, root, branch)
    admin = users['admin']
    today = fields.Date.context_today(admin)

    customers, vendors = _step_parties(senv)
    products = _step_products(senv, root)
    _step_inventory(senv, root, products, customers, vendors)
    _step_purchasing(senv, root, products, vendors, today)
    _step_finance(senv, root, branch, products, customers, vendors, today)
    _step_sales(senv, root, branch, products, customers, users, today)
    _step_crm(senv, root, products, customers, users, today)
    _step_pmo(senv, root, customers, users, today)
    _step_personal_tasks(senv, root, admin, today)
    _step_hr(senv, root, users, today)
    _step_helpdesk(senv, root, customers, users)
    _step_documents(senv, root, admin)
    _step_operations(senv, root, users)
    _step_meetings(senv, root, users, today)
    _step_appointments(senv, root, customers, today)
    _step_chat_and_ai(senv, root, users)
    # The seeding grant: the read-only applications are writable, and replies unlimited, only while their sample rows
    # are created.
    _write_policy(profile, {**features, **dict.fromkeys(DEMO_READ_ONLY_KEYS, True), 'inbox.messages_out': None})
    _step_inbox(senv, root, customers, users)
    _step_telephony(senv, root, customers, users, today)
    _write_policy(profile, features)

    senv.flush_all()
    return _verify_seeded_state(senv, profile, admin, initial_base_url=initial_base_url)


def _run_in_odoo_shell(env) -> None:
    try:
        counts = seed_demo(env)
    except Exception:  # noqa: BLE001 - rollback and fail loudly when piped into odoo shell
        env.cr.rollback()
        traceback.print_exc(file=sys.stderr)
        raise SystemExit(1) from None
    env.cr.commit()
    sys.stderr.write(f'demo seed counts: {counts}\n')
    sys.stderr.flush()
    print(SEED_MARKER, flush=True)  # noqa: T201 -- the template build reads this marker from the shell output


if __name__ == '__main__' and 'env' in globals():
    _run_in_odoo_shell(globals()['env'])

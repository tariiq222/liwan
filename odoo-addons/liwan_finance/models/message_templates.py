# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message templates registered by the Finance application in ``liwan.message.template.registry``."""
from odoo import api, models

from .payment_reminder import MAIL_KIND

PAYMENT_REMINDER_TEMPLATE = {
    'key': MAIL_KIND,
    'owner': 'liwan_finance',
    'app': 'finance',
    'feature_key': 'finance.enabled',
    'channels': ('email', 'sms'),
    'auto_channels': ('email',),
    'title_ar': 'تذكير بسداد الفاتورة',
    'title_en': 'Invoice payment reminder',
    'description_ar': (
        'يُرسل تلقائيًا للعميل حسب جدول التذكيرات للفواتير المستحقة غير المسددة. '
        'يُضاف رابط الدفع الإلكتروني تلقائيًا عند تفعيل الدفع الإلكتروني.'
    ),
    'description_en': (
        'Sent automatically to customers on the reminder schedule for unpaid invoices. '
        'The online payment link is appended automatically when online payments are enabled.'
    ),
    'variables': (
        {
            'key': 'company_name',
            'label_ar': 'اسم الشركة',
            'label_en': 'Company name',
            'sample_ar': 'شركة النور للتجارة',
            'sample_en': 'Al-Noor Trading Co.',
        },
        {
            'key': 'customer_name',
            'label_ar': 'اسم العميل',
            'label_en': 'Customer name',
            'sample_ar': 'مؤسسة الرواد',
            'sample_en': 'Al-Rowad Est.',
        },
        {
            'key': 'number',
            'label_ar': 'رقم الفاتورة',
            'label_en': 'Invoice number',
            'sample_ar': 'INV/2026/0001',
            'sample_en': 'INV/2026/0001',
        },
        {
            'key': 'amount',
            'label_ar': 'المبلغ المستحق',
            'label_en': 'Amount due',
            'sample_ar': '1,150.00 ر.س.',
            'sample_en': 'SAR 1,150.00',
        },
        {
            'key': 'due_date',
            'label_ar': 'تاريخ الاستحقاق',
            'label_en': 'Due date',
            'sample_ar': '2026-11-20',
            'sample_en': '2026-11-20',
        },
    ),
    'default_subject_ar': 'تذكير بالدفع: {{number}}',
    'default_subject_en': 'Payment reminder: {{number}}',
    'default_body_ar': (
        'مرحبًا {{customer_name}}،\n\n'
        'تذكير من {{company_name}} بسداد الفاتورة {{number}}.\n'
        'المبلغ المستحق: {{amount}}\n'
        'تاريخ الاستحقاق: {{due_date}}'
    ),
    'default_body_en': (
        'Hello {{customer_name}},\n\n'
        'A reminder from {{company_name}} to pay invoice {{number}}.\n'
        'Amount due: {{amount}}\n'
        'Due date: {{due_date}}'
    ),
    'default_sms_ar': 'تذكير من {{company_name}}: الفاتورة {{number}} بمبلغ {{amount}} مستحقة في {{due_date}}.',
    'default_sms_en': 'Reminder from {{company_name}}: invoice {{number}} for {{amount}} is due on {{due_date}}.',
}


class LiwanFinanceMessageTemplates(models.AbstractModel):
    _inherit = 'liwan.message.template.registry'

    @api.model
    def _liwan_message_templates(self):
        return (
            *super()._liwan_message_templates(),
            PAYMENT_REMINDER_TEMPLATE,
        )

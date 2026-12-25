# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message templates registered by the Sales application in ``liwan.message.template.registry``."""
from odoo import api, models

from .quotation_document import MAIL_KIND_CONFIRMATION, MAIL_KIND_QUOTATION


def _sales_variables(number_label_ar, number_label_en):
    return (
        {
            'key': 'customer',
            'label_ar': 'اسم العميل',
            'label_en': 'Customer name',
            'sample_ar': 'شركة المدار',
            'sample_en': 'Almadar Co.',
        },
        {
            'key': 'company',
            'label_ar': 'اسم المنشأة',
            'label_en': 'Company name',
            'sample_ar': 'ليوان للخدمات',
            'sample_en': 'Liwan Services',
        },
        {
            'key': 'number',
            'label_ar': number_label_ar,
            'label_en': number_label_en,
            'sample_ar': 'S00042',
            'sample_en': 'S00042',
        },
    )


SALES_TEMPLATES = (
    {
        'key': MAIL_KIND_QUOTATION,
        'owner': 'liwan_sales',
        'app': 'sales',
        'feature_key': 'sales.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': 'إرسال عرض سعر',
        'title_en': 'Quotation sent',
        'description_ar': (
            'تُرسل للعميل عند إرسال عرض السعر مع رابط صفحته العامة وملف PDF.'
        ),
        'description_en': (
            'Sent to the customer when a quotation is emailed along with its public page link and PDF.'
        ),
        'variables': _sales_variables('رقم عرض السعر', 'Quotation number'),
        'default_subject_ar': 'عرض سعر {{number}}',
        'default_subject_en': 'Quotation {{number}}',
        'default_body_ar': 'مرحبًا {{customer}}، أرسلت لك {{company}} عرض السعر {{number}}. افتح الرابط لقراءته.',
        'default_body_en': 'Hello {{customer}}, {{company}} sent you quotation {{number}}. Open the link to read it.',
        'default_sms_ar': 'مرحبًا {{customer}}، أرسلت لك {{company}} عرض السعر {{number}}.',
        'default_sms_en': 'Hello {{customer}}, {{company}} sent you quotation {{number}}.',
    },
    {
        'key': MAIL_KIND_CONFIRMATION,
        'owner': 'liwan_sales',
        'app': 'sales',
        'feature_key': 'sales.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': 'تأكيد الطلب',
        'title_en': 'Order confirmed',
        'description_ar': (
            'تُرسل للعميل عند تأكيد الطلب مع رابط صفحته العامة.'
        ),
        'description_en': (
            'Sent to the customer when an order is confirmed along with its public page link.'
        ),
        'variables': _sales_variables('رقم الطلب', 'Order number'),
        'default_subject_ar': 'تأكيد الطلب {{number}}',
        'default_subject_en': 'Order {{number}} confirmed',
        'default_body_ar': 'مرحبًا {{customer}}، أكّدت {{company}} طلبك {{number}}. افتح الرابط لقراءته.',
        'default_body_en': 'Hello {{customer}}, {{company}} confirmed your order {{number}}. Open the link to read it.',
        'default_sms_ar': 'مرحبًا {{customer}}، أكّدت {{company}} طلبك {{number}}.',
        'default_sms_en': 'Hello {{customer}}, {{company}} confirmed your order {{number}}.',
    },
)


class LiwanSalesMessageTemplates(models.AbstractModel):
    _inherit = 'liwan.message.template.registry'

    @api.model
    def _liwan_message_templates(self):
        return (
            *super()._liwan_message_templates(),
            *SALES_TEMPLATES,
        )

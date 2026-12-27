# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message templates registered by the Support Desk application in ``liwan.message.template.registry``."""
from odoo import api, models

from .helpdesk_service import CLOSED_MAIL_KIND, STAGE_MAIL_KIND


def _helpdesk_variables(stage_sample_ar, stage_sample_en):
    return (
        {
            'key': 'company',
            'label_ar': 'اسم المنشأة',
            'label_en': 'Company name',
            'sample_ar': 'ليوان للخدمات',
            'sample_en': 'Liwan Services',
        },
        {
            'key': 'number',
            'label_ar': 'رقم التذكرة',
            'label_en': 'Ticket number',
            'sample_ar': 'HT00042',
            'sample_en': 'HT00042',
        },
        {
            'key': 'reference',
            'label_ar': 'مرجع التذكرة',
            'label_en': 'Ticket reference',
            'sample_ar': 'HT00042: توقف الطابعة',
            'sample_en': 'HT00042: Printer is down',
        },
        {
            'key': 'stage',
            'label_ar': 'المرحلة الحالية',
            'label_en': 'Current stage',
            'sample_ar': stage_sample_ar,
            'sample_en': stage_sample_en,
        },
    )


HELPDESK_TEMPLATES = (
    {
        'key': STAGE_MAIL_KIND,
        'owner': 'liwan_helpdesk',
        'app': 'helpdesk',
        'feature_key': 'helpdesk.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': 'تغيّر حالة التذكرة',
        'title_en': 'Ticket status changed',
        'description_ar': (
            'تُرسل للعميل عند انتقال التذكرة إلى مرحلة جديدة مع رابط صفحة المتابعة عند تفعيلها.'
        ),
        'description_en': (
            'Sent to the customer when a support ticket moves to a new stage, with the portal link when enabled.'
        ),
        'variables': _helpdesk_variables('قيد المعالجة', 'In progress'),
        'default_subject_ar': 'تغيّرت حالة طلبك {{number}}',
        'default_subject_en': 'Your request {{number}} changed status',
        'default_body_ar': 'مرحبًا، أصبحت حالة طلبك {{reference}} لدى {{company}} «{{stage}}».',
        'default_body_en': 'Hello, the status of your request {{reference}} at {{company}} is now "{{stage}}".',
        'default_sms_ar': '{{company}}: أصبحت حالة طلبك {{number}} «{{stage}}».',
        'default_sms_en': '{{company}}: your request {{number}} is now "{{stage}}".',
    },
    {
        'key': CLOSED_MAIL_KIND,
        'owner': 'liwan_helpdesk',
        'app': 'helpdesk',
        'feature_key': 'helpdesk.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': 'إغلاق التذكرة',
        'title_en': 'Ticket closed',
        'description_ar': (
            'تُرسل للعميل عند إغلاق التذكرة مع رابط صفحة المتابعة عند تفعيلها.'
        ),
        'description_en': (
            'Sent to the customer when a support ticket is closed, with the portal link when enabled.'
        ),
        'variables': _helpdesk_variables('مغلقة', 'Closed'),
        'default_subject_ar': 'تم إغلاق طلبك {{number}}',
        'default_subject_en': 'Your request {{number}} is closed',
        'default_body_ar': 'مرحبًا، أصبحت حالة طلبك {{reference}} لدى {{company}} «{{stage}}».',
        'default_body_en': 'Hello, the status of your request {{reference}} at {{company}} is now "{{stage}}".',
        'default_sms_ar': '{{company}}: تم إغلاق طلبك {{number}} ({{stage}}).',
        'default_sms_en': '{{company}}: your request {{number}} is closed ({{stage}}).',
    },
)


class LiwanHelpdeskMessageTemplates(models.AbstractModel):
    _inherit = 'liwan.message.template.registry'

    @api.model
    def _liwan_message_templates(self):
        return (
            *super()._liwan_message_templates(),
            *HELPDESK_TEMPLATES,
        )

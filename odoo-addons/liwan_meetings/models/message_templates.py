# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message templates registered by the Meetings application in ``liwan.message.template.registry``."""
from odoo import api, models

from .meeting_invitation import MAIL_KIND_INVITATION, MAIL_KIND_UPDATE

MEETING_VARIABLES = (
    {
        'key': 'name',
        'label_ar': 'عنوان الاجتماع',
        'label_en': 'Meeting title',
        'sample_ar': 'مراجعة العمليات الأسبوعية',
        'sample_en': 'Weekly Ops Review',
    },
    {
        'key': 'organizer',
        'label_ar': 'المنظّم',
        'label_en': 'Organizer',
        'sample_ar': 'سارة العلي',
        'sample_en': 'Sara Al-Ali',
    },
    {
        'key': 'when',
        'label_ar': 'موعد الاجتماع',
        'label_en': 'Meeting time',
        'sample_ar': '2026-05-01 10:00 - 11:00 (+03)',
        'sample_en': '2026-05-01 10:00 - 11:00 (+03)',
    },
)

MEETING_TEMPLATES = (
    {
        'key': MAIL_KIND_INVITATION,
        'owner': 'liwan_meetings',
        'app': 'meetings',
        'feature_key': 'meetings.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': 'دعوة إلى اجتماع',
        'title_en': 'Meeting invitation',
        'description_ar': (
            'تُرسل للمشاركين عند دعوتهم إلى اجتماع أو سلسلة اجتماعات مع تفاصيل الموعد وملف التقويم.'
        ),
        'description_en': (
            'Sent to attendees when invited to a meeting or series with schedule details and calendar invite.'
        ),
        'variables': MEETING_VARIABLES,
        'default_subject_ar': 'دعوة إلى اجتماع: {{name}}',
        'default_subject_en': 'Meeting invitation: {{name}}',
        'default_body_ar': 'دعاك {{organizer}} إلى اجتماع.',
        'default_body_en': '{{organizer}} invited you to a meeting.',
        'default_sms_ar': 'دعاك {{organizer}} إلى اجتماع {{name}} في {{when}}.',
        'default_sms_en': '{{organizer}} invited you to {{name}} at {{when}}.',
    },
    {
        'key': MAIL_KIND_UPDATE,
        'owner': 'liwan_meetings',
        'app': 'meetings',
        'feature_key': 'meetings.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': 'تحديث موعد الاجتماع',
        'title_en': 'Meeting updated',
        'description_ar': (
            'تُرسل للمشاركين عند تعديل موعد اجتماع مدعوين إليه مع التفاصيل المحدّثة وملف التقويم.'
        ),
        'description_en': (
            'Sent to attendees when a meeting they are invited to is rescheduled, with updated details and calendar invite.'
        ),
        'variables': MEETING_VARIABLES,
        'default_subject_ar': 'تحديث موعد الاجتماع: {{name}}',
        'default_subject_en': 'Meeting updated: {{name}}',
        'default_body_ar': 'غيّر {{organizer}} موعد اجتماع أنت مدعو إليه.',
        'default_body_en': '{{organizer}} changed a meeting you are invited to.',
        'default_sms_ar': 'غيّر {{organizer}} موعد اجتماع {{name}} إلى {{when}}.',
        'default_sms_en': '{{organizer}} moved {{name}} to {{when}}.',
    },
)


class LiwanMeetingsMessageTemplates(models.AbstractModel):
    _inherit = 'liwan.message.template.registry'

    @api.model
    def _liwan_message_templates(self):
        return (
            *super()._liwan_message_templates(),
            *MEETING_TEMPLATES,
        )

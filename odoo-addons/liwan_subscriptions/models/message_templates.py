# Part of Odoo. See LICENSE file for full copyright and licensing details.
"""Message templates registered by the Subscriptions application in ``liwan.message.template.registry``."""
from odoo import api, models


def _variables(date_label_ar, date_label_en):
    return (
        {
            'key': 'reference',
            'label_ar': 'مرجع الاشتراك',
            'label_en': 'Subscription reference',
            'sample_ar': 'SUB-00001',
            'sample_en': 'SUB-00001',
        },
        {
            'key': 'date',
            'label_ar': date_label_ar,
            'label_en': date_label_en,
            'sample_ar': '2027-02-01',
            'sample_en': '2027-02-01',
        },
        {
            'key': 'company_name',
            'label_ar': 'اسم الشركة',
            'label_en': 'Company name',
            'sample_ar': 'شركة النور للتقنية',
            'sample_en': 'Al-Noor Tech Co.',
        },
        {
            'key': 'customer_name',
            'label_ar': 'اسم العميل',
            'label_en': 'Customer name',
            'sample_ar': 'مؤسسة الرواد',
            'sample_en': 'Al-Rowad Est.',
        },
    )


def _descriptor(
    key, title_ar, title_en, description_ar, description_en, date_label_ar, date_label_en,
    default_subject_ar, default_subject_en, default_body_ar, default_body_en, default_sms_ar, default_sms_en,
):
    return {
        'key': f'subscriptions.{key}',
        'owner': 'liwan_subscriptions',
        'app': 'subscriptions',
        'feature_key': 'subscriptions.enabled',
        'channels': ('email', 'sms'),
        'auto_channels': ('email',),
        'title_ar': title_ar,
        'title_en': title_en,
        'description_ar': description_ar,
        'description_en': description_en,
        'variables': _variables(date_label_ar, date_label_en),
        'default_subject_ar': default_subject_ar,
        'default_subject_en': default_subject_en,
        'default_body_ar': default_body_ar,
        'default_body_en': default_body_en,
        'default_sms_ar': default_sms_ar,
        'default_sms_en': default_sms_en,
    }


SUBSCRIPTION_TEMPLATES = (
    _descriptor(
        'founding_ending',
        title_ar='قرب انتهاء الفترة التأسيسية',
        title_en='Founding period ending',
        description_ar='يُرسل للعميل قبل انتهاء الفترة التأسيسية لاشتراكه وبداية الفوترة.',
        description_en='Sent to the customer before their subscription founding period ends and billing begins.',
        date_label_ar='تاريخ بدء الفوترة',
        date_label_en='Billing start date',
        default_subject_ar='نهاية الفترة التأسيسية: {{reference}}',
        default_subject_en='Founding period ending: {{reference}}',
        default_body_ar=(
            'مرحبًا {{customer_name}}،\n\n'
            'تنتهي الفترة التأسيسية لاشتراككم {{reference}} لدى {{company_name}} قريبًا وتبدأ فوترته في {{date}}.'
        ),
        default_body_en=(
            'Hello {{customer_name}},\n\n'
            'The founding period of your subscription {{reference}} with {{company_name}} is ending. '
            'Billing starts on {{date}}.'
        ),
        default_sms_ar='{{company_name}}: تنتهي الفترة التأسيسية لاشتراككم {{reference}} وتبدأ الفوترة في {{date}}.',
        default_sms_en='{{company_name}}: Founding period for subscription {{reference}} ends soon; billing starts {{date}}.',
    ),
    _descriptor(
        'payment_overdue',
        title_ar='تذكير بسداد الاشتراك',
        title_en='Subscription payment overdue',
        description_ar='يُرسل للعميل عند بدء فترة السماح بعد تأخر سداد دفعة الاشتراك.',
        description_en='Sent to the customer when the grace period starts after a missed subscription payment.',
        date_label_ar='آخر موعد للسداد قبل الإيقاف',
        date_label_en='Payment deadline before suspension',
        default_subject_ar='تذكير بالسداد: {{reference}}',
        default_subject_en='Payment reminder: {{reference}}',
        default_body_ar=(
            'مرحبًا {{customer_name}}،\n\n'
            'لم نستلم دفعة اشتراككم {{reference}} لدى {{company_name}}. نرجو السداد قبل {{date}} لتجنب إيقاف الخدمة.'
        ),
        default_body_en=(
            'Hello {{customer_name}},\n\n'
            'We have not received the payment for your subscription {{reference}} with {{company_name}}. '
            'Please pay before {{date}} to avoid suspension.'
        ),
        default_sms_ar='{{company_name}}: دفعة الاشتراك {{reference}} متأخرة. يرجى السداد قبل {{date}} لتجنب الإيقاف.',
        default_sms_en='{{company_name}}: Payment for subscription {{reference}} is overdue. Pay before {{date}} to avoid suspension.',
    ),
    _descriptor(
        'suspended',
        title_ar='إيقاف الاشتراك مؤقتًا',
        title_en='Subscription suspended',
        description_ar='يُرسل للعميل عند إيقاف اشتراكه مؤقتًا بسبب عدم السداد بعد انتهاء فترة السماح.',
        description_en='Sent to the customer when their subscription is temporarily suspended for non-payment.',
        date_label_ar='آخر موعد لإعادة التفعيل',
        date_label_en='Deadline to restore service',
        default_subject_ar='إيقاف الاشتراك: {{reference}}',
        default_subject_en='Subscription suspended: {{reference}}',
        default_body_ar=(
            'مرحبًا {{customer_name}}،\n\n'
            'أُوقف اشتراككم {{reference}} لدى {{company_name}} مؤقتًا لعدم السداد. '
            'يمكنكم إعادة تفعيله بالسداد قبل {{date}} وإلا انتهى.'
        ),
        default_body_en=(
            'Hello {{customer_name}},\n\n'
            'Your subscription {{reference}} with {{company_name}} is suspended for non-payment. '
            'Pay before {{date}} to restore it, or it will end.'
        ),
        default_sms_ar='{{company_name}}: أُوقف اشتراككم {{reference}} مؤقتًا لعدم السداد. سددوا قبل {{date}} لإعادة التفعيل.',
        default_sms_en='{{company_name}}: Subscription {{reference}} is suspended for non-payment. Pay before {{date}} to restore it.',
    ),
    _descriptor(
        'suspension_ending',
        title_ar='قرب انتهاء الاشتراك الموقوف',
        title_en='Suspended subscription ending soon',
        description_ar='يُرسل للعميل قبل انتهاء مهلة الإيقاف وإنهاء الاشتراك نهائيًا.',
        description_en='Sent to the customer before the suspension period expires and the subscription ends.',
        date_label_ar='تاريخ انتهاء الاشتراك',
        date_label_en='Subscription end date',
        default_subject_ar='قرب انتهاء الاشتراك: {{reference}}',
        default_subject_en='Subscription about to end: {{reference}}',
        default_body_ar=(
            'مرحبًا {{customer_name}}،\n\n'
            'ينتهي اشتراككم الموقوف {{reference}} لدى {{company_name}} في {{date}} ما لم يتم السداد.'
        ),
        default_body_en=(
            'Hello {{customer_name}},\n\n'
            'Your suspended subscription {{reference}} with {{company_name}} ends on {{date}} unless it is paid.'
        ),
        default_sms_ar='{{company_name}}: ينتهي اشتراككم الموقوف {{reference}} في {{date}} ما لم يتم السداد.',
        default_sms_en='{{company_name}}: Suspended subscription {{reference}} ends on {{date}} unless paid.',
    ),
    _descriptor(
        'ended',
        title_ar='انتهاء الاشتراك',
        title_en='Subscription ended',
        description_ar='يُرسل للعميل عند انتهاء اشتراكه.',
        description_en='Sent to the customer when their subscription ends.',
        date_label_ar='تاريخ الانتهاء',
        date_label_en='End date',
        default_subject_ar='انتهاء الاشتراك: {{reference}}',
        default_subject_en='Subscription ended: {{reference}}',
        default_body_ar=(
            'مرحبًا {{customer_name}}،\n\n'
            'انتهى اشتراككم {{reference}} لدى {{company_name}} بتاريخ {{date}}.'
        ),
        default_body_en=(
            'Hello {{customer_name}},\n\n'
            'Your subscription {{reference}} with {{company_name}} ended on {{date}}.'
        ),
        default_sms_ar='{{company_name}}: انتهى اشتراككم {{reference}} بتاريخ {{date}}.',
        default_sms_en='{{company_name}}: Your subscription {{reference}} ended on {{date}}.',
    ),
)


class LiwanSubscriptionsMessageTemplates(models.AbstractModel):
    _inherit = 'liwan.message.template.registry'

    @api.model
    def _liwan_message_templates(self):
        return (
            *super()._liwan_message_templates(),
            *SUBSCRIPTION_TEMPLATES,
        )

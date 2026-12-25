# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanHrFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'hr.enabled',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'presets': (
                    {
                        'id': 'small',
                        'label_ar': 'شركة صغيرة',
                        'label_en': 'Small company',
                        'features': (
                            'hr.leave', 'hr.payroll',
                        ),
                    },
                    {
                        'id': 'medium',
                        'label_ar': 'شركة متوسطة',
                        'label_en': 'Medium company',
                        'features': (
                            'hr.leave', 'hr.payroll', 'hr.shifts', 'hr.warnings', 'hr.expenses', 'hr.custody',
                            'hr.assets',
                        ),
                    },
                    {
                        'id': 'large',
                        'label_ar': 'شركة كبيرة',
                        'label_en': 'Large company',
                        'features': (
                            'hr.leave', 'hr.payroll', 'hr.shifts', 'hr.warnings', 'hr.expenses', 'hr.custody',
                            'hr.assets', 'hr.recruitment', 'hr.onboarding', 'hr.offboarding', 'hr.insurance',
                        ),
                    },
                ),
            },
            {
                'key': 'hr.leave',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'الإجازات',
                'label_en': 'Leave',
            },
            {
                'key': 'hr.recruitment',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'التوظيف',
                'label_en': 'Recruitment',
            },
            {
                'key': 'hr.shifts',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'الورديات',
                'label_en': 'Shifts',
            },
            {
                'key': 'hr.onboarding',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'استقبال الموظفين',
                'label_en': 'Onboarding',
            },
            {
                'key': 'hr.offboarding',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'إنهاء الخدمة',
                'label_en': 'Offboarding',
            },
            {
                'key': 'hr.assets',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'الأصول',
                'label_en': 'Assets',
            },
            {
                'key': 'hr.warnings',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'الإنذارات الإدارية',
                'label_en': 'Warnings',
            },
            {
                'key': 'hr.insurance',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'التأمين الطبي',
                'label_en': 'Medical insurance',
            },
            {
                'key': 'hr.payroll',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'requires': ('hr.leave',),
                'label_ar': 'الرواتب',
                'label_en': 'Payroll',
            },
            {
                'key': 'hr.expenses',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'label_ar': 'المصروفات',
                'label_en': 'Expenses',
            },
            {
                'key': 'hr.custody',
                'type': 'boolean',
                'owner': 'liwan_hr',
                'module': 'liwan_hr',
                'parent': 'hr.enabled',
                'requires': ('hr.expenses',),
                'label_ar': 'العهد',
                'label_en': 'Custody',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_hr'},
        )

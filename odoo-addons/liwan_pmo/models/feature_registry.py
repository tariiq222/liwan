# Part of Odoo. See LICENSE file for full copyright and licensing details.
from odoo import api, models


class LiwanPmoFeatureRegistry(models.AbstractModel):
    _inherit = 'liwan.feature.registry'

    @api.model
    def _liwan_feature_definitions(self):
        return super()._liwan_feature_definitions() + (
            {
                'key': 'pmo.enabled',
                'type': 'boolean',
                'owner': 'liwan_pmo',
                'module': 'liwan_pmo',
            },
            {
                'key': 'pmo.change_control',
                'type': 'boolean',
                'owner': 'liwan_pmo',
                'module': 'liwan_pmo',
                'parent': 'pmo.enabled',
                'label_ar': 'طلبات تغيير النطاق والميزانية',
                'label_en': 'Scope and budget change requests',
            },
            {
                'key': 'pmo.baselines',
                'type': 'boolean',
                'owner': 'liwan_pmo',
                'module': 'liwan_pmo',
                'parent': 'pmo.enabled',
                'label_ar': 'خطوط الأساس',
                'label_en': 'Baselines',
            },
            {
                'key': 'pmo.evm',
                'type': 'boolean',
                'owner': 'liwan_pmo',
                'module': 'liwan_pmo',
                'parent': 'pmo.enabled',
                'label_ar': 'القيمة المكتسبة',
                'label_en': 'Earned value',
            },
            {
                'key': 'projects.max_projects',
                'type': 'limit',
                'owner': 'liwan_pmo',
                'module': 'liwan_pmo',
                'label_ar': 'عدد المشاريع',
                'label_en': 'Projects',
            },
        )

    @api.model
    def _liwan_module_definitions(self):
        return super()._liwan_module_definitions() + (
            {'id': 'liwan_pmo'},
        )

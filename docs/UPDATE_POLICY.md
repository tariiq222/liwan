# سياسة تحديث مصادر GitHub — 2026-09-10

قبل تغيير نسخة مصدر خارجي معتمدة من GitHub، اعرض التغييرات وأثرها وانتظر موافقة طارق في المحادثة. لا يعني فحص metadata أو قراءة مصدر أو جلب مراجع Git وحده اعتماد نسخة جديدة أو دمجها.
التثبيت والبناء والمعاينة والاختبارات المحلية للنسخ المعتمدة لا تتطلب موافقة تحديث؛ تبقى حدود العزل والتفويض للعمل نفسه سارية. لا تُعد هذه العبارة تفويضًا لتغيير dependency أو lockfile أو مصدر Odoo.
موافقة التحديث تبقى من طارق في المحادثة، ولا يغطيها التفويض الدائم في [integration-rules.md](agents/integration-rules.md).
تبقى قواعد حماية البيانات ومصدر Odoo ومنع الاختبار على `liwan_dev` وodoo19 وشروط الدمج والنشر مستقلة.

قبل تقييم أي تحديث لمحرك Odoo، اقرأ [مرجع تقييم تحديث محرك Odoo](odoo-update-assessment.md):
فيه منهج القياس، ونقاط الاشتباك الحساسة، والبوابات الإلزامية، ولا يُنفّذ تحديثًا بنفسه.

Before or after updating Odoo or pypdf: check the PDF `/ID` shim and remove it if upstream handles it
([Local workarounds over Odoo](odoo-update-assessment.md#9-local-workarounds-over-odoo)).

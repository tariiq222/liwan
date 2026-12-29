# خريطة مساحة عمل ليوان

مرجع الواجهة الوحيد هو [DESIGN.md](../DESIGN.md)، ومنه [فهرس المكونات](design-system/components.md) و[مرجع Nuxt UI](design-system/nuxt-ui-reference.md). هذا الملف يحدد مكان العمل والأوامر الحية فقط؛ لا يحتفظ بسجلات تسليم مؤرخة (تاريخها في Git). الحالة الحية تُفحص ولا تُقرأ من وثيقة.

## نسخة العمل

نسخة تطوير المنتج المحلية هي `/Users/tariq/code/liwan` على `main`، ومستودع GitHub اسمه `liwan` (الـ remote هو `origin`، `https://github.com/tariiq222/liwan.git`، ويتتبعه `main`). نسخ المهام المؤقتة (بأي اسم فرع عادي، مثل `<area>-<slug>`) تُنشأ من أحدث `main` بمساحات dependencies وتوليد ومنافذ وقواعد اختبار مستقلة، ولا تُحذف نسخة تستخدمها عملية حية.

- صفحات ومكونات التطبيق: `apps/web/app`؛ التطبيق لا يعتمد على معاينة مستقلة.
- مصدر Odoo وإعداداته في `/Users/tariq/code/odoo` للقراءة فقط.
- التطوير المحلي المعتاد: Nuxt `3000` وOdoo `8069`. ملف apps/web/.env الخاص بالنسخة الرئيسية يحدد قاعدة `liwan_dev` صراحةً؛ لا تختبر على `liwan_dev` أو `odoo19`.
- التطوير يجري في مجموعة مسارات (lanes) تحت `.worktrees/`، لأي أداة وبدون أسماء ثابتة: مهمة واحدة وفرع واحد ومسار واحد وجلسة كتابة واحدة. عدد المسارات يحدده المالك ويزيد بـ `wt lane add`. المجلد الرئيسي يبقى على `main` للمالك. القواعد في [parallel-work.md](parallel-work.md#lane-pool).
- إصدار Node هو المثبّت في `.nvmrc`. لكل worktree تثبيت dependencies وملفات Nuxt مولّدة مستقلة. الأمر `npm run dev` يقرأ ملف `.env.worktree` المحلي تلقائيًا ليستخدم قاعدة النسخة ومنافذ Nuxt/Odoo وWebSocket الخاصة بها. المنافذ `3100` و`3103` محجوزة لإدارة البائع؛ المخصّص يستبعدهما للنسخ الجديدة ولا يغيّر حجوزات النسخ الموجودة.

قبل العمل، تحقق من الحالة الحية:

```sh
git status --short --branch
git worktree list
git branch --show-current
git tag -l 'archive/*'
```

لفحص الفروع غير المدمجة وحالة المسارات الحية، شغّل `git branch --no-merged origin/main` و`npm run wt -- status`.

قواعد العزل وملكية الملفات والخدمات في [parallel-work.md](parallel-work.md)، والمعمارية والعقود في [AGENTS.md](../AGENTS.md).

## الأرشفة والاسترداد

العمل غير المدمج الذي لم يُحسم يُحفظ في وسم موسوم `archive/<name>` قبل إزالة فرعه (تنظيف الفروع بـ `python3 -B tools/wt.py gc` بعد الدمج وفق [integration-rules.md](agents/integration-rules.md)). قائمة الوسوم الحية هي ناتج الأمر أعلاه، لا جدول في وثيقة. نسخ الاسترداد الكاملة خارج المستودع (حزم Git ومواد التخزين) تحت `/Users/tariq/Archives/liwan/<تاريخ>/`؛ تحقق من وجود المجلد قبل الاعتماد عليه (عند مراجعة 2026-12-19 لم يكن هذا المجلد موجودًا على جهاز التطوير).

تقارير التقدم والتسليم المؤقتة وخطط التنفيذ المنجزة لا تتحول إلى تعليمات نشطة، ولا تُنقل تلقائيًا إلى أرشيف داخل المصدر؛ عند اعتماد إزالتها يبقى تاريخها في Git. قبل أي حذف، تحقق من ملكية الوثيقة والإحالات واعتماد الأدوات عليها، واحفظ القرارات والأدلة المطلوبة في المرجع المالك. لا تطبق التنظيف على عقد معتمد أو دليل قبول ما زال مرجعيًا للأدوات لمجرد أن عنوانه مؤرخ؛ تاريخ الدليل وحدود SHA والبيئة يبقيانه دليلًا لسياقه، لا شهادة جاهزية حالية. لا تغيير في شرط تفويض الحذف أو حفظ أعمال الآخرين. [أرشيف الواجهة](archive/ui/README.md) ليس وجهة تلقائية لوثائق جديدة.

## CI — GitHub Actions

CI is the `ci` workflow in [`.github/workflows/ci.yml`](../.github/workflows/ci.yml). The procedure,
required checks, authorization and live-protection caveats are owned by
[integration-rules.md](agents/integration-rules.md); check commands by [testing.md](testing.md#ci-workflow),
migrations by [migrations.md](migrations.md).
The control-plane live-PG suites run serially by design: its `test` script sets
`--no-file-parallelism` and a 60s hook timeout because the suites share one scratch control database and TRUNCATE
the same tables.

## مراجع الاستضافة والتجارة

- الحالة الموحدة لنماذج الاستضافة وبوابات الإطلاق: [saas-hosting-direction-status.md](project-closure/saas-hosting-direction-status.md).
- العقد المعتمد: [hosting and acceptance contract](superpowers/specs/liwan-shared-saas-and-sovereign-deployment.md).
- سجلات القبول المرجعية التي تقرؤها الأدوات: [shared-live-acceptance](verification/shared-live-acceptance.md)، [shared-isolation-matrix](verification/shared-isolation-matrix.md)، [shared-first-tenant-acceptance](verification/shared-first-tenant-acceptance.md)، [shared-restore-acceptance](verification/shared-restore-acceptance.md)، وسجلات `cp1-*`.
- تشغيل SaaS التجاري: [saas-commercial-runbook.md](operations/saas-commercial-runbook.md).
- [توزيع الخدمات المعتمد](operations/liwan-infrastructure.md) و[شروط انتقال كل دور](operations/environment-bringup.md#liwan-topology). تحقق من الحالة الفعلية لكل خادم قبل أي عمل تشغيلي.
- [مواصفة لوحة البائع المنفصلة](superpowers/specs/2026-10-15-liwan-vendor-admin-separation-design.md) تصف المسار الانتقالي. يتيح R5 أيضًا عميل التحكم داخل طبقة ليوان الخاصة. تظل واجهة الشركة الموحدة هدف العمل اليومي وتبقى اللوحة السابقة حتى تحقق بوابات الاستغناء.
- التحديثات المستمرة: [التصميم](superpowers/specs/2026-10-16-liwan-continuous-updates-design.md) و[سجل القبول](verification/2026-10-16-continuous-updates.html).

## الرواتب السعودية: بوابات الإطلاق المفتوحة

قسم الرواتب في `liwan_hr` وجسر `liwan_hr_finance` منفّذان ومختبَران محليًا ([المواصفة](superpowers/specs/2026-10-20-hr-saudi-payroll-design.md)، [الخطة](superpowers/plans/2026-10-21-hr-saudi-payroll.md)). نجاح الاختبارات المحلية ليس اعتمادًا للإطلاق؛ تبقى هذه البوابات مفتوحة:

- نسب التأمينات الاجتماعية في `data/hr_gosi_rate_data.xml` (النظام القديم والجديد 2025–2028 وغير السعودي، مع فصل الخليجيين لإدخال نسب مد الحماية حسب الدولة) ومعادلات مكافأة نهاية الخدمة (المواد 84–87 في `data/hr_eos_case_data.xml` و`models/payroll_math.py`) طوبقت وأُكّدت بتاريخ 2026-11-27؛ تبقى مراجعة المخصص الشهري والقيد المحاسبي مع محاسب قانوني سعودي مفتوحة.
- أعمدة ملف حماية الأجور في الملف الأساسي `profile_mudad_wps` (`data/hr_payroll_file_profile_data.xml`، وسم `VERIFY`) تُطابَق مع قالب مُدد الحالي، ويُضاف ملف خاص لكل بنك عند طلب العميل.
- ملف حماية الأجور والملف البنكي يُقرآن من لقطة بيانات الدفع المحفوظة عند اعتماد المسيّر، لا من التعويضات الحية. مسيّر اعتُمد قبل `19.0.1.12.0` وبقيت لقطته بلا آيبان لا يُصحَّح من الواجهة؛ تصحيحه إجراء خارج المنتج، ولا يوجد له ملف إجراء موثّق في المستودع.
- قراران مؤجلان بشرط من المالك وغير منفّذين: الإلغاء المسجّل لإجازات الموظف عند خروجه (يُفتح بعد اعتماد تصميم نقطة امتداد تحفظ تاريخ الإجازة وتعالج الموظف بلا حساب وعزل الشركة)، وسقف فترة التجربة وفق المادة ٥٣ (يُفتح بعد نص رسمي حالي من وزارة الموارد البشرية). حتى ذلك لا يفرض ليوان أيًّا منهما.
- حدود معروفة: لا حضور وانصراف بعد؛ كل شركة تنشأ تحصل على نسخة خاصة من هيكل الرواتب السعودي (والشركات القائمة تحصل عليها بالترحيل)، فتحسب كل شركة مسيّرها دون نسخ يدوي؛ الإعداد والاعتماد قدرتان منفصلتان (`hr.payroll.config` و`hr.payroll.approve`)، ودور `payroll_manager` الجاهز يجمعهما مع الإدارة، وفصل المهام بإنشاء دورين مخصصين من إدارة الأدوار، دور يملك القراءة والإعداد ودور يملك القراءة والاعتماد (مثبت باختبار)، والممنوع في كل حال اعتماد مسيّر يحمل قسيمة المعتمِد نفسه؛ البنك يُختار في نموذج التعويضات من قائمة البنوك السعودية.

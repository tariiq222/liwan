# سجل تعميم لغة تصميم الاجتماعات على `apps/web`

سجل حالة حيّ لمتابعة التنفيذ، وليس سياسة تصميم. المرجع الملزم للشكل هو [DESIGN.md](../../DESIGN.md)، وقواعد العمل في [AGENTS.md](../../AGENTS.md) و[parallel-work.md](../parallel-work.md). تُحدَّث الحالات بعده فقط، ولا تُعدَّل حالة بند قبل دمج PR الخاص به. القواعد الواردة هنا تنسيق لهذه الجولة بين اللينات، ولا تنشئ سياسة جديدة ولا تتقدم على المراجع المذكورة.

آخر تحديث: 2026-11-27 · `main` (`23ba4d2df`) · المنسّق: `lead-settings-p3-pmo`

## دلالة الرموز

| الرمز | المعنى |
|---|---|
| `[ ]` | لم يبدأ |
| `[~]` | قيد التنفيذ في لين مفتوح |
| `[x]` | منفّذ ومتحقق في فرعه؛ لا يعني مدموجًا حتى يُسجَّل رقم الـPR في سجل الدمج |
| `[!]` | موقوف، ويُذكر السبب في سطر البند |
| `[-]` | خارج النطاق بقرار مسجّل |

## خط الأساس المقاس (2026-11-25)

الأرقام أدناه خط أساس مؤرَّخ يُحفظ كما هو. قياس لاحق في 2026-12-19 على `main` (`01da8ade3`) وجد 462 ملف صفحة تحت `apps/web/app/pages`؛ أعِد القياس قبل أي مقارنة (`find apps/web/app/pages -name '*.vue' | wc -l`).

| الفئة | العدد |
|---|---|
| ملفات الصفحات تحت `apps/web/app/pages` | 360 |
| صفحات قوائم تشغيلية (بلا `/new`) | 69 |
| صفحات سجلات تشغيلية | 55 |
| لوحات إنشاء (`/new`) | 53 |
| صفحات إعدادات | 85 |
| أسطح خاصة | 82 |
| صفحات عامة خارج النطاق | 15 |
| تطبيقات بشريط جانبي صريح (`sidebar.ts`) | 2 (meetings, pmo) |
| قوائم على النمط الكامل (KPI + FilterBar + DataTable) | 3 (meetings) |
| صفحات بلا عمود خصائص `#aside` من أصل 55 | 25 |

## قواعد تنسيق هذه الجولة (ليست سياسة)

- تطبيق واحد = لين واحد في الجولة الواحدة: `i18n/locales/{ar,en}/<app>*.json` و`modules/<app>/manifest.ts` ملفان مفردان.
- صفحات `settings/apps/<app>/**` تتبع namespace التطبيق نفسه، فتُنفَّذ في لين التطبيق لا في لين إعدادات منفصل.
- `packages/ui/**` و`DESIGN.md` و`tools/ui_policy.py` مجمّدة بعد PR-0؛ أي حاجة جديدة تعود إلى PR مشترك صغير ثم rebase.
- ممنوع على كل اللينات لمس `common.json` و`settings.json` إلا اللين المنصّي.
- لا تغيير في العقود أو الصلاحيات أو روابط المباشر والرجوع والفلاتر.
- كل لين يملك `pages/<app>/**` و`components/<app>/**` و`modules/<app>/**` وملفات لغته.

## المرحلة 0: البنية المشتركة (مانعة)

اللين: `web-ui-record-hero` · الحالة: `[~]`

- [x] 0.1 `packages/ui/app/components/shared/layout/RecordHero.vue`: بطل السجل المشترك (هوية + بيانات أطراف ومواعيد + بطاقات مؤشر)، مستخرج من `apps/web/app/pages/meetings/[id].vue`.
- [x] 0.2 قصة `apps/web/stories/shared/RecordHero.stories.ts` مع `storyContext`.
- [x] 0.3 اختبار وحدة في `packages/ui/test/` يغطي التخطيط والحالات (فاتح، ملغى، بلا مؤشرات).
- [x] 0.4 فتحة `#kpis` في `SharedListPage` مع تشغيل `kpi-toggle` تلقائيًا عند وجودها، واختبار تصيير في `packages/ui/app/components/shared/layout/__tests__/ListPage.test.ts` يثبت زرًا واحدًا، واختفاءه حين يملك الإطار الإجراءات، وترتيبه بعد الترويسة وقبل شريط الأدوات.
- [x] 0.5 نقل `kpiLink` إلى `packages/ui/app/utils/kpiLink.ts` مع اختبار، وتحديث استيراد الاجتماعات.
- [x] 0.6 تسجيل المكوّن في `STORYBOOK_COMPONENTS` و`LAYER_COMPONENTS` داخل `tools/ui_policy.py`.
- [x] 0.7 فقرة `SharedRecordHero` في `DESIGN.md` §5 وجملة الفتحة `#kpis` في §6، وسطر في `docs/design-system/components.md`.
- [x] 0.8 تحويل `meetings/[id].vue` إلى `RecordHero` بلا تغيير بصري، ونقل شريط مؤشرات القائمة إلى `#kpis`.
- [x] 0.9 الفحوص: `ui_policy` (PASS)، `arch_policy` (PASS)، `packages/ui` (91 ملفًا/741 اختبارًا)، `apps/web` (854/7748)، و`vue-tsc` (PASS بحد ذاكرة 8GB).

## الجولات

### R1: التطبيقات الصغيرة (4 لينات متوازية)

#### meetings (`web-meetings-finish`) — مدموج في #884
- [x] `meetings/calendar.vue`: زر الإنشاء يحمل `data-shortcut-create` ويتعطّل حتى الترطيب؛ الفلاتر كانت أصلًا `FilterBar embedded` بصفّين.
- [x] `meetings/follow-up`: شريط المؤشرات في `#kpis` والمفتاح تلقائي.
- [x] `meetings/series`: شريط المؤشرات في `#kpis`.
- [x] `meetings/series/[id].vue`: خصائص السلسلة في `#aside`، وبقيت التبويبات في رأس الصفحة (أُزيل بطل مكرر بعد المراجعة).
- [-] وسم عدد في رأس التقويم: غير ممكن بلا مساس `SharedTimelineFrame`، و`total` يشمل نافذة 7 أيام سابقة فلا يطابق الشهر.

#### helpdesk + appointments (`web-helpdesk-appointments`) — مدموج في #886
- [x] `helpdesk/index`: العمود الأول عنوان + `SharedRecordNumber` مع `meta.title`، `StatusBadge`، والترقيم وأعمدة SLA كما هي.
- [x] `helpdesk/[id]`: إجراءات الأقسام في `SharedRecordSection #actions`، حراسة تهيئة على الدمج والنسخ، وحذف مراقب السجلات الأخيرة الميت.
- [x] شريط جانبي لـ helpdesk: التذاكر والتقارير بعدّادات من ملخص التذاكر، مع `anyCapabilities` (تشمل `helpdesk.tickets.read`).
- [x] `appointments/index`: شريط مؤشرات في `#kpis` (الإجمالي من استعلام القائمة بلا طلب إضافي)، فلاتر صفّين، `SharedDataTable` بعنوان ورقم سجل، وترقيم من `total` مع `offset`.
- [x] `appointments/[id]`: بطل `SharedRecordHero` (الوقت عنوانًا) وخصائص في `#aside`.
- [x] شريط جانبي للمواعيد بعدّاد اليوم.
- [x] `settings/apps/appointments`: بطاقات على نمط الإعدادات بلا تغيير سلوك.
- [-] حقل بحث في فلاتر الحجوزات: العقد `.strict()` يرفض `q`، وتغييره يمس الـAPI.
- [-] صف «أنواع المواعيد»: لا توجد صفحة أنواع ولا مسار؛ أُزيل الرابط المضلِّل بدل صف وهمي.

#### operations (`web-operations-design`) — مدموج في #885
- [x] `operations/index`, `pending`, `monitoring`: كانت على النمط (KPI + FilterBar + جدول + ترقيم).
- [x] `/account/requests` (`operations/self/index`): شريط مؤشرات للطلبات الشخصية في `#kpis`.
- [x] `operations/[id]` و`self/[id]`: لوحة الخصائص صارت تشمل الغرض وعدد المراحل، وأزرار القرار والمرفق في `#actions`.
- [x] شريط جانبي للعمليات: ثلاثة صفوف بعدّادات `limit: 1` تحت جذر استعلام العمليات.
- [x] `settings/apps/operations/processes`: `SharedFilterBar` و`SharedDataTable` بعمود عنوان + رقم سجل.

#### commercial: crm + customers + sales + products (`web-commercial-design`) — مدموج في #887
- [x] `crm/opportunities/index`: شريط مؤشرات في `#kpis` (مفتوحة، فازت، خسرت، متابعة مستحقة).
- [x] `crm/opportunities/[id]`: `SharedRecordHero` بدل `<dl>` اليدوي، بلا تكرار مع لوحة الخصائص، وتسميات قراءة للهاتف والمسؤول والمرحلة.
- [x] `customers/index` و`customers/[id]`: مؤشرات (إجمالي بلا رابط، نشط، مؤرشف)، وسجل ببطل و`#aside`.
- [x] `sales/index`: مؤشرات عروض/طلبات/ملغاة، `sales/[id]` و`sales/reports` على النمط.
- [x] `products/index` و`products/[id]`: مؤشرات (إجمالي، سلع، خدمات) وسجل على النمط.
- [x] أشرطة جانبية للتطبيقات الأربعة بعدّادات `limit: 1`، وعدّاد الاستيراد في CRM محمي بالميزة `crm.import`.
- [-] `crm/audit` و`crm/imports` و`crm/index`: بقيت خارج نطاق R1؛ أُغلق توحيد تباعد `settings/apps/crm` في المرحلة 1 لتوحيد الإعدادات (`web-settings-phase1`).

## ملاحظات عامة من R1
- [x] `total` لا يمرَّر إلى مؤشرات أثناء `placeholderData` (القوائم الأربع التجارية)، فلا يعرض المؤشر رقم الفلتر السابق.
- [x] `lastPageOffset` صار مساعدًا واحدًا في `utils/routeQuery.ts` يستخدمه «أعمالي» والمواعيد.
- [x] `AppSidebarCounts.feature` جديد: عدّاد لا يُطلب أصلًا إذا كانت ميزته مغلقة.

### R2: التطبيقات الكبيرة (4 لينات متوازية) — الجولة مدموجة في #889 و#890 و#891 و#892

> قراءة هذا القسم: البنود أدناه هي **نطاق التخطيط الأول** لهذه الجولة، لا قائمة ما نُفِّذ. الحالة الفعلية لكل تطبيق هي «ملخص R2 المنفَّذ» في نهاية القسم، وهو المرجع: يذكر ما شُحن وما أُجّل بقرار وبأي سبب. بند ما زال `[ ]` ولم يرد في الملخص لم يُنفَّذ ولم يُتخذ له قرار بعد، فيُعامل مؤجَّلًا بلا ادعاء إنجاز.

#### hr-core (`web-hr-core`)
- [ ] `hr/index` و`hr/employees/index`: شريط مؤشرات (نشط، على رأس العمل، بلا مدير، قيد التأهيل) + فلاتر + جدول.
- [ ] `hr/employees/[employeeId]`: بطل + `#aside` + إجراءات التبويبات.
- [ ] `hr/departments` و`[departmentId]`: قائمة + سجل.
- [ ] `hr/leave` و`leave/[leaveId]` و`leave/allocations`: قائمة + سجل + مؤشرات.
- [ ] `hr/self/*`: توحيد الرأس والإجراءات.
- [x] `settings/apps/hr`: مجموعات وبطاقات (أُنجزت في المرحلة 1 لتوحيد الإعدادات `web-settings-phase1`).
- [ ] شريط جانبي لـ hr بعدّادات الموظفين والإجازات + «المفتوحة مؤخرًا» للموظفين.
- [ ] `hr.json` مفاتيح جديدة فقط.

#### finance (`web-finance-design`)
- [ ] `finance/sales/invoices` و`[id]` و`credit-notes`: قائمة + سجل.
- [ ] `finance/purchases/bills` و`refunds`: قائمة + سجل.
- [ ] `finance/accounting/entries` و`accounts`: قائمة + سجل.
- [ ] `finance/bank/statements` و`[id]/lines/[lineId]`: قائمة + سجل.
- [ ] `finance/budgets` و`assets` و`partners`: قائمة + سجل.
- [ ] `finance/reports` و`finance/index`: رأس وإجراءات.
- [x] `settings/apps/finance/**`: بطاقات ومجموعات وقوائم `SharedListPage` ومسارات `/new` و`/<id>/edit` (أُنجزت في المرحلة 1 لتوحيد الإعدادات `web-settings-phase1`).
- [ ] شريط جانبي للمالية بعدّادات (فواتير غير مدفوعة، فواتير موردين مستحقة).

#### projects (`web-projects-design`)
- [ ] `projects/[id]/index`: بطل الملخص مع شريط تقدم وبطاقات مؤشر.
- [ ] `projects/[id]/tasks` و`milestones` و`baselines`: مؤشرات + فلاتر.
- [ ] `projects/[id]/register` و`changes` و`meetings`: مؤشرات + جداول.
- [ ] `stakeholders` و`register/[registerId]` و`changes/[changeId]` و`finance/[entryId]` و`baselines/[number]`: `#aside`.
- [x] `settings/apps/projects/catalogs/**`: قائمة `SharedListPage`، وتعديل `SharedPageContainer`، وحالات `SharedForbiddenState`/`SharedNotFoundState` (أُنجزت في المرحلة 1 لتوحيد الإعدادات `web-settings-phase1`).
- [ ] الحفاظ على إطار المشروع و`provideFrameOwnsActions`.

#### inbox (`web-inbox-design`)
- [ ] `inbox/index` و`orders/index`: رأس وفلاتر.
- [ ] `inbox/[id]/[[panel]]`: بطل المحادثة + `#aside`.
- [ ] `inbox/campaigns/**` و`audiences/**`: قائمة + سجل + لوحة إنشاء.
- [ ] `inbox/flows/**` و`reports/**`: قائمة + سجل.
- [x] `settings/apps/inbox/**` (25 صفحة): بطاقات ومجموعات وإجراءات (القوالب المسجّلة). قوائم الإعدادات ومحررّاتها (`departments` و`canned-replies` عبر `/new` و`/<id>/edit`) حُدِّثت في المرحلة 2 لتوحيد الإعدادات `web-settings-phase2`، مع حفظ القنوات والكتالوج والأتمتة على قالب السجل وفق قرار R2.
- [ ] شريط جانبي لـ inbox بعدّادات.

#### ملخص R2 المنفَّذ
- [x] hr-core: شريط إجازات (بانتظار/معتمدة) في `#kpis`، نقل حساب الموظف والتعويضات إلى `#aside`، رابط مستندات القسم زرًا، توحيد رجوع الخدمة الذاتية. (بدون بطاقات لا يدعمها العقد، وبدون شريط جانبي مسطّح.)
- [x] finance: شرائط الفواتير والقيود والميزانيات والأصول وكشوف البنك في `#kpis` من `/summary`، حذف مكوّنات الشرائط الخمسة، إرجاع شريط البنك بعد المراجعة. لا بطل سجل (كان يكرر الرأس والخصائص).
- [x] projects: خصائص أربعة سجلات إلى `#aside`، مؤشرات المعالم بـ`SharedKpiStrip` من الصفوف المحمّلة، `cancelRefetch: false` في المعالم.
- [x] inbox: مؤشرات المحادثات (عرض القائمة فقط) والطلبات والحملات، شريط جانبي بثلاثة أقسام، زر الفرصة، حفظ فلاتر الحملات عند الإنشاء، مفتاح استعلام مشترك للطابورين.
- [x] قرار مسجَّل: صفحات `settings/apps/inbox/**` تبقى على قالب السجل (لوحة خصائص + تبويبات) ولا تُحوَّل إلى قالب الإعدادات، لأن التحويل يفقد الإجراءات والسياق.
- [x] قرار مسجَّل: البطل لا يُضاف إذا كانت معلوماته موجودة في الرأس أو الخصائص الجانبية.

### R3: الرواتب والتوظيف والأصول والإعدادات المنصّية

#### hr-payroll (حسّاس: tester + مراجع حسّاس) — مدموج في #893
- [x] `hr/payroll`: شريط مؤشرات (كل المسيرات، المسودات، بانتظار الاعتماد، المعتمدة) في `#kpis` من `total` فقط، بثلاثة شروط: مسار القائمة + `useKpiVisibility` + `hr.payroll.read`.
- [x] `[runId]/gosi` و`settings/apps/hr/audit` و`payslips/[payslipId]` و`self/pay/*`: كانت على النمط، بلا تغيير.
- [x] اختبار حساس مستقل: صفر مبالغ أو رواتب أو IBAN في البطاقات؛ البوابة تُثبت باختبار يسقط لو أُزيل شرط الصلاحية.
- [-] لا بطاقتا `posted`/`paid`: لا تظهران إلا مع جسر المالية.

#### hr-recruitment — مدموج في #895
- [x] مؤشرات في `#kpis` لسبع قوائم: التوظيف، الوظائف، التأهيل، خطط التأهيل، إنهاء الخدمة، خطط الإنهاء، الإنذارات.
- [x] العمود الأول عنوان + `SharedRecordNumber` و`meta.title` في جداول التوظيف والوظائف والإنذارات ودورات التأهيل والإنهاء.
- [x] سجل المرشح: خصائص التواصل في `#aside`.
- [x] أُصلح عيب نطاق: مفاتيح `job_id`/`stage_id`/`employee_id`/`type_id` كانت تُسقط بصمت فتعرض البطاقات أرقام الشركة بينما القائمة مفلترة. الحل: `computed<HrApplicantInput>` صريح + اختبار يقارن الطلب الفعلي.
- [-] لا مؤشر «بالمرحلة»: واجهة المراحل ترجع أسماء بلا أعداد.
- [-] لا بطل لسجلات الوظيفة/الخطة/الإنذار: الهوية في `SharedIdentityCard`.

#### hr-assets — مدموج في #894
- [x] `hr/assets`: مؤشرات (إجمالي، مسلَّمة، جاهزة)، ولوحة العهدة في `#aside`.
- [x] `hr/shifts`: مؤشرات الورديات المخطَّطة وورديات اليوم؛ `useHrShiftAssignments` تقبل `enabled`.
- [x] `hr/insurance`: شريط الملخص في `#kpis` وبلاطات الخطط (كل/سارية/منتهية).
- [x] توحيد ترويسات `roster` و`schedules`.
- [x] البانيات دُمجت في `hrKpis.ts` بعد المراجعة (لا ملف `hrOpsKpis.ts` موازٍ).
- [x] أُصلح هيدرشن مِسماتش: الشريط يُرسم بعد الترطيب فقط، وأُثبت بقراءة HTML الخادم مباشرة.

#### platform + root (حسّاس في الصلاحيات) — مدموج في #896
- [x] جداول `users`, `roles`, `access-log`, `system/storage`, `subscription/invoices`: العمود الأول عنوان بـ`meta.title`.
- [x] `subscription/activate`: عنوان `h1` مطابق لوصفة `SharedStandalonePage` بما فيها `text-center`.
- [x] `subscription/change` و`work`: توكن المسافة وحجم الزر.
- [x] `tasks`, `notifications`, `search`, `apps`, `account`, `my-tasks`, `notification-digests`: راجعتها فوجدتها على القوالب المشتركة.
- [x] `storage`: الاسم الكامل في `title` بعد أن كان القصّ يخفيه.
- [-] `settings/team/branches`: ليس جدولًا (SharedSubCard + بطاقات)؛ تحويله تغيير بنية.
- [-] لا مساس بتصميم `chat` و`ai` الخاصين.

### R4: الإغلاق

- [x] تمرير إصلاحات المراجعات المفتوحة (كل ملاحظات R1–R3 عولجت قبل الدمج).
- [x] مسح e2e موحّد: 23 ملف spec على مكدس الـmock → **262 ناجحًا، صفر فشل**، 25 متخطّى (تحتاج مكدس أودو الحقيقي).
- [x] تدقيق 390/1440 عربي/إنجليزي فاتح/داكن: **112 تركيبة، صفر تجاوز أفقي**، `dir` صحيح 100%، والوضع الداكن مطبّق عبر آلية التطبيق. اللقطات في `/tmp/r4/shots/` (لا تُحفظ في Git).
- [x] تغطية الشاشات الثلاث التي كانت ترجع 403: المنح الاختياري `mock_caps=ops_desk` يقدّم الآن صفوفًا عربية مولّدة مطابقة لعقود `@liwan/contracts` مع أعداد مؤشرات أداء متطابقة، متحقق منها عبر `r4-staff-surfaces.spec.ts` (**12/12 ناجح** على 390/1440 وعربي/إنجليزي) ومسح **24 تركيبة** (390/1440 × عربي/إنجليزي × فاتح/داكن: صفر تجاوز أفقي، 4–5 صفوف في كل شاشة).
- [x] **عيب قياس عمود العنوان** (اكتُشف من لقطة `/operations` المحشوة): `SharedDataTable` يقيس حدّه الأدنى بـ`tableMinWidth(tableWidth, titleWidth, …)` من العمود الموسوم `meta.title`؛ وكل جدول يضع رقم السجل (48px) عمودًا أولًا **دون** وسم عمود الاسم كان يقيس عنوانه من عمود الرقم، فيرتفع الحد الأدنى ارتفاعة زائدة. القياس في المتصفح قبل الإصلاح وبعده عند 1440px: `/operations` **1205 → 1114 (صفر فائض)**، و`finance/budgets` **1205 → 1114 (صفر)**، و`hr/leave` **1205 → 1122**، و`finance/sales/invoices` و`purchases/bills` **1205 → 1183**، و`finance/accounting/entries` **1205 → 1158**، و`finance/bank/statements` **1205 → 1153**، و`finance/assets` **1205 → 1151**. أُصلح الوسم في `operations/RequestList.vue` و`hr/LeaveList.vue` (الموظف، و`leave_type` حين يُحذف في نطاق «طلباتي») و`finance/{accounting/entries, invoices, bank/statements, budgets, assets}`.
- [x] **الحدّ المتبقي مقصود لا عيب**: ما تبقّى من فائض بعد الإصلاح هو حدّ عمود العنوان 11rem المفروض في الكود لا في `DESIGN.md`: `TITLE_FLOOR_REM = 11` في `packages/ui/app/utils/dataTable.ts:102`، والتعليق المطابق في `packages/ui/app/assets/css/components.css:561-564` («الجدول لا ينزل تحت `--liwan-table-min` + عنوان 11rem، فيتمرر داخل البطاقة») على قوائم أعمدةُها أكثر من عرض البطاقة. وسم `meta.title` يقتضي كذلك قصّ العناوين الطويلة في تلك القوائم إلى سطر واحد على سطح المكتب، مع `:title` يعرض النص كاملًا. تحقّقت من ذلك بالقياس: `finance/sales/invoices` تسعة أعمدة مجموعها الطبيعي 1045px على بطاقة 1114px، فلا يتّسع لها مع عنوان مقروء، والتمرير داخل الإطار هو الجواب المعتمد. لا يزال `helpdesk` و`tasks` بصفر فائض عند 1440 ويتجاوزان عند 1280 و1024 للأسباب نفسها.
- [x] حارس ضد رجوع العيب: `r4-staff-surfaces.spec.ts` يقيس الآن على سطح المكتب `scrollWidth <= clientWidth` على الشاشات الثلاث، فيسقط لو عادت ارتفاعة الوسم.
- [x] تحديث هذا السجل بالحالات والأدلة.
- [x] إرجاع كل اللينات بـ`npm run wt -- done`.
- [ ] **المراجعة البصرية البشرية**: لم تُجرَ بعد، وهي الشرط الوحيد المتبقي قبل إعلان الاكتمال.

### توحيد صفحات الإعدادات — المرحلة 1 (`web-settings-phase1`)

- [x] `settings/apps/hr`: توحيد بطاقات الإعدادات وقوائم القيم البسيطة (`SharedSettingsList`/`SharedSettingsCard`) وحالات الخطأ والصلاحيات.
- [x] `settings/apps/finance/**`: توحيد قوائم الإعدادات على `SharedListPage` والإنشاء/التعديل للسجلات متعددة الحقول وفق قرار 2026-11-27.
- [x] `settings/apps/projects/catalogs/**`: تحويل قائمة الكتالوجات إلى `SharedListPage`، والتعديل إلى `SharedPageContainer`، واستبدال نصوص المنع وعدم الوجود اليدوية بـ`SharedForbiddenState` و`SharedNotFoundState`.
- [x] `settings/apps/crm`: توحيد تباعد بطاقات التبويبات الأربعة (`basics`, `workflow`, `sales`, `privacy`) إلى `gap-(--liwan-gap-card)`.
- [x] `DESIGN.md`: توضيح التمييز بين `SharedSettingsPage` (أقسام الإعدادات) و`SharedListPage` (قوائم الإعدادات الكاملة)، وتثبيت قرار المالك (2026-11-27) لتوحيد التحرير في الإعدادات.
- [x] **المرحلة 2 (متابعة لاحقة):** مراجعة وتوحيد إعدادات `helpdesk` و`inbox` مع حفظ سياق القنوات وإجراءاتها وفق قرار R2 — مدموجة في `#925` (`web-settings-phase2`، كومِت `23ba4d2df`): `helpdesk` (`HelpdeskPolicyCard` على `SharedSettingsCard`، و`HelpdeskValueListSection` على `SharedSettingsList`، ومسارات `/new` و`/[id]/edit` لـ`teams` و`stages` و`sla`)، و`inbox` (`InboxTagsSection` على `SharedSettingsList`، ومسارات `/new` و`/[id]/edit` لـ`departments` و`canned-replies`، مع حفظ القنوات والكتالوج والأتمتة وفق قرار R2).
- [~] **المرحلة 3 (متابعة لاحقة):** توحيد إعدادات `pmo` و`system` و`team` وفق قرار 2026-11-27 — قيد التنفيذ في ثلاث لينات: `web-settings-phase3-pmo` (فئات طلبات التغيير في `pmo` على `SharedSettingsList`)، و`web-settings-phase3-system` (حجوزات الصيانة في إعدادات النظام)، و`web-settings-phase3-team` (محررات السجلات متعددة الحقول في `settings/team/**` على `/new` و`/<id>/edit`).

## خارج النطاق (بقرار)

- [-] صفحات الدخول والعامة: `login`, `register`, `forgot-password`, `reset-password`, `invite`, `join`, `find-workspace`, `book`, `quote`, `pay`, `payment-done`, `setup`, `support`.
- [-] شاشات الطباعة: `meetings/[id]/print` و`subscription/invoices/print/[id]`.
- [-] `chat/**` و`ai/**`: لهما دستور عرض خاص في DESIGN.md §3.

## سجل القرارات

| # | القرار | الحالة | التاريخ |
|---|---|---|---|
| 1 | KPI لكل قائمة تشغيلية تُنتج أرقامًا بحالات أو فترات، واستثناء الإعدادات والقوائم المرجعية | معتمد من المالك | 2026-11-27 |
| 2 | `AppSidebarMenu` لثمانية تطبيقات، و«المفتوحة مؤخرًا» في أربعة | معتمد من المالك | 2026-11-27 |
| 3 | الترتيب: الاجتماعات ثم helpdesk/appointments ثم HR ثم المالية ثم الباقي | معتمد من المالك | 2026-11-27 |
| 4 | الإعدادات 85 صفحة تُوزَّع على لينات التطبيقات، والمنصّية في لين مستقل | معتمد من المالك | 2026-11-27 |
| 5 | الدمج تسلسلي بكلمة المالك بعد كل جولة | معتمد من المالك | 2026-11-27 |
| 6 | توحيد التحرير في الإعدادات: القيمة البسيطة بـ`SharedSettingsList`، والسجل متعدد الحقول عبر `/new` (`SharedCreatePanel`) و`/<id>/edit` (`SharedPageContainer`) بلا محرر مضمّن داخل القائمة | معتمد من المالك | 2026-11-27 |

## سجل الدمج

| PR | الفرع | النطاق | الحالة | التاريخ |
|---|---|---|---|---|
| #882 | `web-ui-record-hero` | المرحلة 0 | مدموج | 2026-11-25 |
| #884 | `web-meetings-finish` | R1 الاجتماعات | مدموج | 2026-11-25 |
| #885 | `web-operations-design` | R1 العمليات | مدموج | 2026-11-25 |
| #886 | `web-helpdesk-appointments` | R1 الدعم والحجوزات | مدموج | 2026-11-25 |
| #887 | `web-commercial-design` | R1 التجاري | مدموج | 2026-11-25 |
| #889 | `web-r2-projects` | R2 المشاريع | مدموج | 2026-11-25 |
| #890 | `web-r2-inbox` | R2 صندوق الوارد | مدموج | 2026-11-25 |
| #891 | `web-r2-hr-core` | R2 الموارد البشرية | مدموج | 2026-11-25 |
| #892 | `web-r2-finance` | R2 المالية | مدموج | 2026-11-25 |
| #893 | `web-r3-payroll` | R3 الرواتب | مدموج | 2026-11-25 |
| #894 | `web-r3-hr-assets` | R3 الأصول والورديات والتأمين | مدموج | 2026-11-25 |
| #895 | `web-r3-recruitment` | R3 التوظيف والتأهيل والإنذارات | مدموج | 2026-11-25 |
| #896 | `web-r3-platform` | R3 المنصّة والاشتراك | مدموج | 2026-11-25 |
| #899 | `web-r3-payroll` | سجل المراجعة R2+R3 | مدموج | 2026-11-25 |
| #900 | `web-r4-audit` | سجل المراجعة R3+R4 | مدموج | 2026-11-26 |
| #901 | `web-r4-rules` | قاعدتا البطل والترطيب في DESIGN | مدموج | 2026-11-26 |
| #902 | `web-r4-a11y` | فتح صفوف الجداول المكدّسة بلوحة المفاتيح | مدموج | 2026-11-26 |
| #903 | `web-r4-ux` | فجوات UX: الرواتب، المواعيد، سجل CRM، قصّ العناوين | مدموج | 2026-11-26 |
| #904 | `web-r4-parity` | تطابق جداول HR وشريط CRM مع المرجع | مدموج | 2026-11-26 |
| #906 | `web-r4-mock-ops` | منح اختياري لصلاحيات الشاشات الثلاث في الـmock | مدموج | 2026-11-26 |
| #908 | `web-r4-ledger` | إغلاق سجل التعميم بأدلة R4 | مدموج | 2026-11-26 |
| #911 | `web-r4-seed` | بيانات mock عربية للشاشات الثلاث مع اختبارات العقد | مدموج | 2026-11-26 |
| #915 | `web-restore-911` | استعادة ملفات #911 بعد التراجع الصامت في #912 | مدموج | 2026-11-27 |
| #916 | `web-r4-polish` | وسم عمود العنوان في سبعة جداول وحارس التمرير | مدموج | 2026-11-27 |
| #919 | `tools-silent-revert-guard` | حارس ضد التراجع الصامت لدمجات `main` | مدموج | 2026-11-27 |
| #920 | `web-projects-title-meta` | وسم عمود العنوان في جداول المشاريع وتحديث مراجع `storyContext` واعتماد القرارات | مدموج | 2026-11-27 |
| #921 | `web-inbox-orders-table` | تحويل قائمة طلبات رسائل العملاء إلى `SharedDataTable` و`SharedListFooter` | مدموج | 2026-11-27 |
| #922 | `web-settings-phase1` | المرحلة 1 لتوحيد صفحات الإعدادات (HR والمالية والمشاريع وCRM وقاعدة DESIGN.md) | مدموج | 2026-11-27 |
| #925 | `web-settings-phase2` | المرحلة 2 لتوحيد صفحات الإعدادات (الدعم الفني ورسائل العملاء) | مدموج | 2026-11-27 |

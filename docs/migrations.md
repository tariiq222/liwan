# سياسة الإصدارات والترحيل

**خط إصدار واحد.** كل addon يحمل `19.0.X.Y.Z`. الوسم `release/<version>` على `main` هو الإصدار.

## متى أرفع الإصدار؟

أي تغيير يمسّ مخطط القاعدة أو بيانات قائمة: حقل مخزَّن جديد أو محذوف أو متغيّر النوع، `required` جديد،
قيد SQL، إعادة تسمية موديل/حقل/xmlid، تغيير على بيانات `noupdate="1"`، تضييق record rule يعتمد على تعبئة بيانات.
التغييرات البرمجية البحتة لا ترفع الإصدار.

## كيف؟

1. ارفع `version` في `__manifest__.py` للـaddon المتأثر (Z للتصحيح، Y لتغيير مخطط).
2. أنشئ `odoo-addons/<addon>/migrations/<version>/`:
   - `pre-*.py`  قبل تحميل الموديلات (إعادة تسمية أعمدة/جداول).
   - `post-*.py` بعد التحميل (تعبئة بيانات؛ ORM عبر `api.Environment(cr, SUPERUSER_ID, {})`).
   - `end-*.py`  بعد تحديث كل الوحدات.
   كل ملف: ترويسة Odoo + `def migrate(cr, version):` ويبدأ بـ `if not version: return` (تثبيت جديد).
3. لا تغيير بيانات؟ ضع `migrations/<version>/README.md` بجملة تشرح السبب. الحارس يقبله.
4. الترحيل idempotent ولا يخمّن: حالة غامضة ⇒ `raise` برسالة تحدد المطلوب من المشغّل.

## حذف addon

addon محذوف من الشجرة يترك في قاعدة مثبّتة سابقًا صف الوحدة (يبقى `to upgrade` ويعدّه Odoo حالة غير متسقة)
وصفوف `ir.model.data` الخاصة به، ومنها `base.module_<addon>`. تُنسى كلها هكذا:

1. أضف اسمه إلى `REMOVED_ADDONS` في `odoo-addons/liwan_api/models/removed_addons.py`، ومعه إصدار `liwan_api` الذي ينساه ترحيله
   (الإصدار المرفوع في الخطوة 2): `'<addon>': '<version>'`. تعتمد عليه استعادة النسخ الاحتياطية الأقدم لتعرف هل سيعمل الترحيل على قاعدتها.
2. ارفع إصدار `liwan_api` وأنشئ `migrations/<version>/end-forget_removed_addons.py` يستدعي
   `forget_removed_addons`. لكل حذف لاحق إصدار `liwan_api` جديد بترحيله الخاص: القاعدة التي بلغت الإصدار الحالي
   لا تعيد تشغيل السكربت القديم.
3. `forget_removed_addons` تنسى الوحدة وxml ids ولا تحذف أي سجل، فهي لـaddon لا يملك سجلات بيانات
   (لا ACL ولا rule ولا view ولا cron ولا ملف بيانات). الـaddon الذي يملكها يسلّم xml ids إلى مالكها الجديد
   قبل نسيانه، وإلا ترفض الدالة وتسمّي الـaddon والموديلات.
4. التسليم بـ`hand_over_xml_ids(env, source, target, names)` من الملف نفسه: تنقل xml ids المسمّاة من `source` إلى
   `target` عبر ORM ويبقى السجل نفسه برقمه وروابطه. تُستدعى من ترحيل `pre-*` في إصدار جديد للمالك الجديد، فيجد ملف
   بياناته xml id مسلَّمًا ويحدّث السجل بدل إنشاء سجل ثانٍ. الدالة idempotent، وترفض إن كان `target` يملك الاسم من قبل.
   مثال 19.0.1.5.0 من `liwan_api`: سلّم `liwan_ai.group_ai_indexer` لنفسه في `pre`، وتسلّم `liwan_crm` و`liwan_tasks`
   صفوف ACL من جسريهما في `pre` كل منهما، ثم نسي ترحيل `end` في `liwan_api` الجسور بعد تحديث كل الوحدات.
   مثال 19.0.1.7.0 من `liwan_api`: دُمجت جسور `liwan_access_hr` و`liwan_documents_hr` و`liwan_hr_operations` في `liwan_hr`
   (19.0.1.22.0) وجسر `liwan_documents_pmo` في `liwan_pmo` (19.0.1.14.0)
   وجسر `liwan_inbox_payments` في `liwan_inbox` وجسر `liwan_appointments_payments` في `liwan_appointments`، وتسلّم
   التطبيقات xml ids الجسور في ترحيل `pre` ثم نسي ترحيل `end` في `liwan_api` الجسور الستة.
   مثال 19.0.1.8.0 من `liwan_api`: دُمج جسر `liwan_sales_payments` في `liwan_sales`، وسلّم `liwan_sales` xml ids الجسر في
   ترحيل `pre` ثم نسي ترحيل `end` في `liwan_api` الجسر.
   صفوف `ir.model` و`ir.model.fields` وما يشبهها التي يكتبها Odoo لـaddon يوسّع موديلات فقط لا تمنع.
   القاعدة العامة: بعد تسليم xml id تُرقّى الوحدة المالكة الجديدة مع الوحدات التي تشير إليه. مثلًا نُقلت مجموعة فهرسة الـAI
   إلى `liwan_api` (19.0.1.5.0) وملفات ACL في التطبيقات تشير إلى `liwan_api.group_ai_indexer`، فقاعدة أقدم من هذا الإصدار
   تُرقّى بـ`-u liwan_api` (يسحب معه تابعيه المثبّتين) أو `-u all`. ترقية `liwan_crm` أو `liwan_tasks` أو `liwan_ai`
   وحدها على قاعدة كهذه تفشل لأن الـexternal id غير موجود.

## فحوص قراءة قبل الإصدار

ترحيل يرفض حالة غامضة يوقف الإصدار في نافذة الصيانة. شغّل فحصه على كل قاعدة عميل قبل الإصدار الذي يحمله، وعالج كل صف قبل البدء.

- `liwan_core` 19.0.1.26.0: الفرع يحمل الرقم الضريبي والدولة من شركته الأم، مؤرشفًا كان أو نشطًا. يوقف `pre-branch-identity.py`
  الترقية عند فرع يحمل غيرهما، وعند فرع بلا دولة تختلف عملته أو طريقة تسعيره عن الشركة التي يتبعها مباشرة بعد تسجيل قيود، لأن Odoo
  لا يقبل كتابة دولته ولا تعديل هذين الإعدادين. لا صفوف يعني أن الترحيل يمر. القاعدة التي لا محاسبة فيها ليس فيها
  `account_move_line` ولا `account_price_include`، فاحذف منها تعبير `locked_settings` وشرطه في السطر الأخير، كما يفعل الترحيل نفسه.

  ```sql
  SELECT * FROM (
    SELECT b.id, bp.name AS branch, rp.name AS root, b.active,
           COALESCE(bp.vat, '') <> '' AND bp.vat IS DISTINCT FROM rp.vat AS other_vat,
           bp.country_id IS NOT NULL AND bp.country_id IS DISTINCT FROM rp.country_id AS other_country,
           bp.country_id IS NULL AND rp.country_id IS NOT NULL AND (
             b.currency_id <> p.currency_id AND EXISTS (
               SELECT 1 FROM account_move_line l JOIN res_company c ON c.id = l.company_id
                WHERE c.parent_path LIKE r.parent_path || '%')
             OR b.account_price_include IS DISTINCT FROM p.account_price_include AND EXISTS (
               SELECT 1 FROM account_move_line l JOIN res_company c ON c.id = l.company_id
                WHERE c.parent_path LIKE b.parent_path || '%')
           ) AS locked_settings
      FROM res_company b
      JOIN res_partner bp ON bp.id = b.partner_id
      JOIN res_company p ON p.id = b.parent_id
      JOIN res_company r ON r.id = split_part(b.parent_path, '/', 1)::int
      JOIN res_partner rp ON rp.id = r.partner_id
     WHERE b.parent_id IS NOT NULL
  ) branches WHERE other_vat OR other_country OR locked_settings;
  ```

  يعالجها المشغّل في `odoo shell` بالإصدار الحالي، لا من الواجهة: صفحة الشركة تخفي الرقم حين لا رقم للشركة الأم، والفرع المؤرشف
  لا جلسة له، والدولة لا تُعدَّل منها.

  - `other_vat` أو `other_country`: اكتب على الفرع قيمتي الشركة الأم، أو صحّح الأم إن كان الخطأ فيها. الكيان القانوني الثاني
    يحتاج مساحة عمل خاصة به.

    ```python
    branch = env['res.company'].browse(BRANCH_ID)
    root = branch.root_id
    branch.write({'vat': root.vat, 'country_id': root.country_id.id})
    env.cr.commit()
    ```

  - `locked_settings`: قرار محاسبي قبل الترقية، لأن قيود الفرع سُجلت بإعداد غير إعداد المنشأة. لا يحلّه أمر جاهز: الإصدار الحالي يرفض
    كتابة الدولة على الفرع وعلى جهة اتصاله أيضًا، لأنها تعيد حساب دولته الضريبية فيقارن Odoo إعداداته بإعدادات الشركة الأعلى.

- `liwan_finance` 19.0.1.31.0: كل فرع يأخذ بيئة زاتكا من شركته الأم، مؤرشفًا كان أو نشطًا. يوقف `post-one-zatca-environment.py` الترقية
  عند فرع في الإنتاج وشركته الأم ليست فيه، لأن الإنتاج نهائي، وعند فرع بيئته غير بيئة الأم وعملته أو طريقة تسعيره غير ما في الشركة الأعلى
  مباشرة وفيه قيود. لا صفوف يعني أن الترحيل يمر.

  ```sql
  SELECT * FROM (
    SELECT b.id, bp.name AS branch, rp.name AS root, r.l10n_sa_api_mode AS root_environment, b.active,
           b.l10n_sa_api_mode = 'prod' AS production,
           b.currency_id <> p.currency_id AND EXISTS (
             SELECT 1 FROM account_move_line l JOIN res_company c ON c.id = l.company_id
              WHERE c.parent_path LIKE r.parent_path || '%')
           OR b.account_price_include IS DISTINCT FROM p.account_price_include AND EXISTS (
             SELECT 1 FROM account_move_line l JOIN res_company c ON c.id = l.company_id
              WHERE c.parent_path LIKE b.parent_path || '%') AS locked_settings
      FROM res_company b
      JOIN res_partner bp ON bp.id = b.partner_id
      JOIN res_company p ON p.id = b.parent_id
      JOIN res_company r ON r.id = split_part(b.parent_path, '/', 1)::int
      JOIN res_partner rp ON rp.id = r.partner_id
     WHERE b.parent_id IS NOT NULL AND b.l10n_sa_api_mode <> r.l10n_sa_api_mode
  ) branches WHERE production OR locked_settings;
  ```

  - `production`: انقل الشركة الأم إلى الإنتاج من إعدادات المالية بالإصدار الحالي. إن توقفت الترقية عندها فاستعد نسخة ما قبلها، وانقل الشركة الأم
    بذلك الإصدار، ثم أعد الترقية.
  - `locked_settings` دون `production`: قرار محاسبي قبل الترقية، لأن قيود الفرع سُجلت بإعداد غير إعداد المنشأة، ولا يحلّه أمر جاهز.

  النسخ نفسه في `end-one-zatca-environment.py`، فيشمل الفرع الذي لا دولة له حتى لو أعيدت الترقية يدويًا. الفرع الذي لا ينقصه إلا الرقم الضريبي
  يأخذ الرقم وحده. الفرع الذي تتغير بيئته يفقد شهادات يومياته ويُربط
  من جديد. وعلى قاعدة الاستيج أضف `LIWAN_ZATCA_TEST_DOCUMENTS=1` إلى ملف البيئة المشترك قبل الإصدار
  ([التفصيل](finance/zatca-production-readiness.md#test-documents)).

- `liwan_finance` 19.0.1.32.0: رمز يومية المبيعات فريد في المنشأة كلها (الشركة الأم وفروعها، والمؤرشف منها محسوب)، لأن Odoo يرقّم المستندات به.
  ويتعارض الرمز أيضًا مع `R` أو `D` قبله، فهما أرقام الإشعارات الدائنة والمدينة، ومع رمز لا يختلف عنه إلا بسنة في آخره (`S2025` و`S2026`)،
  لأن Odoo يعيد كتابة السنة. وتُعرف اليومية برمزها وبرموز السلاسل التي أصدرتها معًا: Odoo يكمل آخر رقم في اليومية مهما صار رمزها.
  - اليومية النشطة التي رقّمت مستندات وتعارضت مع يومية للشركة الأم، أو مع يومية نشطة أخرى رقّمت، توقف الترقية في `pre-sale-journal-codes.py`
    ويسمّيها بالشركة واليومية والرمز والسلاسل.
  - اليومية التي لم ترقّم أي مستند تأخذ الرمز الحر التالي (`INV1` ثم `INV2`) إن تعارضت. تبقى يومية الشركة الأم على رمزها، إلا إن لم ترقّم شيئًا
    وكانت يومية أخرى قد أصدرت أرقامًا بذلك الرمز.
  - لا يتكرر رقم في المنشأة: كل سلسلة (`sequence_prefix`) أصدرتها أي يومية في المنشأة، والمؤرشفة منها محسوبة، إما أن تملك آخر أرقامها اليومية
    النشطة التي تنتجها رموزها، أو لا تنتجها أي يومية نشطة. ورموز اليومية هي رمزها الحالي ورموز ما أصدرته، ومع كل منها `R` و`D`. والسلسلة التي لم
    تبدأها اليومية النشطة تُحسب صفرًا، ويشمل ذلك السنوات الماضية والقادمة. اليومية النشطة المرقّمة التي تخالف هذا توقف الترقية.
  - اليومية المؤرشفة لا تصدر أرقامًا فلا تُطلب معالجتها هي. يتغير رمزها إن كان رمز يومية أخرى، وتبقى أرقامها الصادرة كما هي.

  الاستعلام التالي يعرض ما سيوقف الترقية، ولا صفوف يعني أن الترحيل يمر. `clashing_codes` هي رموز اليومية والسلاسل المتعارضة كما هي مخزنة،
  و`last_numbers` و`other_last_numbers` آخر رقم في كل سلسلة لليوميتين، و`other_active` هل اليومية الأخرى نشطة. الرمز الذي فيه `/` يُقرأ كاملًا
  (`N/1` في `N/1/2026/`).
  يقارن الاستعلام السنة النهائية ذات الأربعة أرقام منفصلةً عن باقي الرمز؛ الرموز المنتهية برقمين (`S25` و`S26`) تبقى مختلفة، وكذلك `S~` و`S2025`.
  عند تعدد يوميات الشركة الأم، يحسب أولًا أيها يحتفظ برمزه بترتيب الترحيل (المرقّمة ثم الأقدم)، ويستبعد من المقارنة مع الفروع اليومية غير المرقّمة
  التي سيغيّر الترحيل رمزها لتعارضها مع يومية سابقة احتُفظ بها.
  المؤرشفة لا تظهر إلا في أعمدة `other_`، ويبيّن `company_active` هل الشركة نفسها مؤرشفة.

  ```sql
  WITH RECURSIVE every_sale AS (
    SELECT j.id, j.code, j.active, j.name ->> 'en_US' AS journal, c.name AS company, c.active AS company_active,
           c.parent_id IS NULL AS is_root, split_part(c.parent_path, '/', 1)::int AS root_id
      FROM account_journal j
      JOIN res_company c ON c.id = j.company_id
     WHERE j.type = 'sale'
  ), sale AS (
    SELECT * FROM every_sale WHERE active
  ), numbered AS (
    SELECT m.journal_id AS id, COALESCE(m.sequence_prefix, '') AS prefix, COALESCE(m.sequence_number, 0) AS number,
           COALESCE(substring(m.sequence_prefix FROM '^(.*)/(?:(?:19|20|21)[0-9]{2}|[0-9]{2}-[0-9]{2})/$'),
                    split_part(m.sequence_prefix, '/', 1), '') AS code,
           m.move_type IN ('out_refund', 'in_refund') AS is_credit, m.debit_origin_id IS NOT NULL AS is_debit
      FROM account_move m
     WHERE COALESCE(m.name, '') NOT IN ('', '/')
  ), issued AS (
    SELECT DISTINCT id, CASE WHEN is_credit THEN regexp_replace(code, '^R', '')
                             WHEN is_debit THEN regexp_replace(code, '^D', '') ELSE code END AS code
      FROM numbered
  ), series AS (
    SELECT id, prefix, max(number) AS last_number, regexp_replace(code, '(?<!\d)(19|20|21)\d\d$', '') AS stem,
           code ~ '(?<!\d)(19|20|21)\d\d$' AS ends_in_year
      FROM numbered GROUP BY id, prefix, code
  ), known AS (
    SELECT id, code, regexp_replace(code, '(?<!\d)(19|20|21)\d\d$', '') AS stem,
           code ~ '(?<!\d)(19|20|21)\d\d$' AS ends_in_year
      FROM (SELECT id, COALESCE(code, '') AS code FROM sale UNION SELECT id, code FROM issued) codes
  ), collisions AS (
    SELECT DISTINCT a.id, b.id AS other_id, x.code
      FROM sale a
      JOIN sale b ON b.root_id = a.root_id AND b.id <> a.id
      JOIN known x ON x.id = a.id
      JOIN known y ON y.id = b.id AND y.ends_in_year = x.ends_in_year
                 AND (y.stem IN (x.stem, 'R' || x.stem, 'D' || x.stem) OR x.stem IN ('R' || y.stem, 'D' || y.stem))
  ), root_ordered AS (
    SELECT id, root_id, row_number() OVER (PARTITION BY root_id ORDER BY (id IN (SELECT id FROM issued)) DESC, id) AS position
      FROM sale WHERE is_root
  ), root_walk (root_id, position, kept_ids) AS (
    SELECT DISTINCT root_id, 0::bigint, ARRAY[]::int[] FROM root_ordered
    UNION ALL
    SELECT candidate.root_id, candidate.position,
           previous.kept_ids || CASE WHEN EXISTS (
             SELECT 1 FROM collisions clash WHERE clash.id = candidate.id AND clash.other_id = ANY(previous.kept_ids)
           ) THEN ARRAY[]::int[] ELSE ARRAY[candidate.id] END
      FROM root_walk previous
      JOIN root_ordered candidate ON candidate.root_id = previous.root_id AND candidate.position = previous.position + 1
  ), kept_roots AS (
    SELECT DISTINCT unnest(kept_ids) AS id FROM root_walk
  ), stopping AS (
    SELECT a.id, b.id AS other_id, x.code
      FROM sale a
      JOIN sale b ON b.root_id = a.root_id AND b.id <> a.id
      JOIN collisions x ON x.id = a.id AND x.other_id = b.id
     WHERE (b.is_root AND NOT a.is_root AND b.id IN (SELECT id FROM kept_roots))
        OR (b.is_root = a.is_root AND b.id IN (SELECT id FROM issued))
    UNION
    SELECT a.id, b.id, x.code
      FROM sale a
      JOIN every_sale b ON b.root_id = a.root_id AND NOT b.active
      JOIN series other ON other.id = b.id
      JOIN known x ON x.id = a.id AND x.ends_in_year = other.ends_in_year AND other.stem IN (x.stem, 'R' || x.stem, 'D' || x.stem)
      LEFT JOIN series own ON own.id = a.id AND own.prefix = other.prefix
     WHERE other.last_number > COALESCE(own.last_number, 0)
  ), last_numbers AS (
    SELECT id, string_agg(prefix || ' ' || last_number, ', ' ORDER BY prefix) AS last_numbers FROM series GROUP BY id
  )
  SELECT a.company, a.company_active, a.id, a.journal, a.code, string_agg(DISTINCT x.code, ', ') AS clashing_codes, mine.last_numbers,
         b.company AS other_company, b.company_active AS other_company_active, b.id AS other_id, b.active AS other_active,
         b.code AS other_code, theirs.last_numbers AS other_last_numbers
    FROM stopping x
    JOIN sale a ON a.id = x.id
    JOIN every_sale b ON b.id = x.other_id
    JOIN last_numbers mine ON mine.id = a.id
    LEFT JOIN last_numbers theirs ON theirs.id = b.id
   GROUP BY a.root_id, a.company, a.company_active, a.id, a.journal, a.code, mine.last_numbers,
            b.company, b.company_active, b.id, b.active, b.code, theirs.last_numbers
   ORDER BY a.root_id, a.company, a.id, b.id;
  ```

  العلاج قبل الترقية بالإصدار الحالي، من يوميات إعدادات المالية: أرشف من اليوميتين صاحبة آخر رقم **أقل**، بعد ترحيل مسوداتها أو حذفها، وأنشئ لشركتها
  يومية مبيعات أخرى، واربطها بزاتكا إن كانت القديمة مربوطة. لو أرشفت صاحبة الرقم الأعلى لأعادت الباقية أرقامها. وإن لم تملك إحداهما آخر رقم في
  كل السلاسل (الفواتير والإشعارات الدائنة والمدينة، في كل سنة)، فأرشف الاثنتين وأنشئ يوميتين جديدتين. أعد الاستعلام بعد كل علاج حتى لا يبقى صف.
  تغيير رمز يومية رقّمت مستندات لا يكفي، ويكفي إعطاء رمز آخر ليومية لم ترقّم أي مستند. وبعد الترقية لا تُستعاد المؤرشفة إن كانت ستكرر رقمًا
  أصدرته يومية أخرى أو قد تصدره يومية نشطة. الأرقام الصادرة لا يغيّرها الترحيل. إن توقفت الترقية فاستعد نسخة ما قبلها، وعالجها بذلك الإصدار، ثم أعد الترقية.

  الفرع المؤرشف (`company_active` خطأ) لا جلسة له، فأرشف يوميته في `odoo shell` بالإصدار الحالي. إن استُعيد الفرع لاحقًا فأنشئ له يومية مبيعات.

  ```python
  env['account.journal'].browse(JOURNAL_ID).action_archive()
  env.cr.commit()
  ```

- `liwan_hr` 19.0.1.31.1: اعتماد واحد يغطي المراحل المتتالية للشخص نفسه في مسار اعتماد الإجازات. الترحيل لا يوقف الترقية. يحوّل
  `post-one-leave-approval.py` كل مسار إجازات غير مؤرشف من `per_stage` إلى `single`، والطلبات المقدَّمة قبله تبقى على وضعها. من أراد
  مرحلتين للشخص نفسه يختارهما من محرر المسار بعد الترقية. المسارات التي ستتغير:

  ```sql
  SELECT id, company_id, name, state FROM liwan_operation_process
   WHERE execution_kind = 'hr_leave' AND state <> 'archived' AND stage_approval_mode = 'per_stage';
  ```

- `liwan_hr` 19.0.1.32.0: الإجازات من أساس الموارد البشرية، والعهد من وحدة المصروفات (`hr.expenses`)، وتبقى العهد مغلقة
  في إعدادات الشركة ما لم يفعّلها المخوّل. يحذف الترحيل مفتاحي `hr.leave` و`hr.custody` من سياسة الميزات الحالية ومن سياسة
  ما بعد التجربة إن وجدت ومن قائمة القراءة المحتفظ بها، دون تغيير بصمتي العقد. يحصل عميل HR على الإجازات ولو كانت مغلقة،
  ويحصل عميل المصروفات على خيار العهد مع بقاء إعداد الشركة كما هو.

  يرفض `pre-validate-modules.py` صفًا يفتح المفتاح المحذوف دون أصله المفتوح، أو يحتفظ بقراءته دون أن يكون الأصل مفتوحًا أو
  محتفظًا بقراءته في **كل سياسة موجودة** (الحالية وما بعد التجربة). فتح الأصل حاليًا وحده لا يحفظ قراءة بعد تجربة تغلقه.
  الفحص قبل أي تعديل: ترحيل `post-leave-feature.py` الموسوم في 19.0.1.31.0 يستبدل مفتاح الإجازات من أصل HR، وقد يخفي
  حالة غير صالحة عند ترقية قاعدة أقدم مباشرة. لذلك يتحقق `pre-32.0` من الصف الأصلي، ثم يحذف `post-merge-modules.py`
  المفتاحين بعد السكربت الموسوم وقبل `_register_hook`. السكربت الموسوم لا يُعدّل. الاستعلام التالي يجب ألا يعيد أي صف:

  ```sql
  SELECT profile.id, policy.name, module.key, module.parent
    FROM liwan_tenant_profile profile
    CROSS JOIN LATERAL (VALUES ('features', profile.features),
                               ('post_trial_features', profile.post_trial_features)) policy(name, features)
    CROSS JOIN (VALUES ('hr.leave', 'hr.enabled'), ('hr.custody', 'hr.expenses')) module(key, parent)
   WHERE policy.features IS NOT NULL
     AND ((policy.features -> module.key = 'true'::jsonb
           AND policy.features -> module.parent IS DISTINCT FROM 'true'::jsonb)
          OR (COALESCE(profile.retained_read_features, '[]'::jsonb) ? module.key
              AND NOT (COALESCE(policy.features -> module.parent = 'true'::jsonb, false)
                       OR COALESCE(profile.retained_read_features, '[]'::jsonb) ? module.parent)))
   ORDER BY profile.id, policy.name, module.key;
  ```

  إن ظهر صف، يعالج المشغّل سياسته بالإصدار الحالي قبل نافذة الترقية؛ لا يفتح الترحيل أصلاً ولا يحتفظ بقراءة بدلاً عن المالك.
  الإيقاف يسمّي رقم `liwan_tenant_profile` والسياسة والمفتاح. الفحص لا يكتب شيئًا، والتنظيف قابل للتكرار.

- `liwan_inbox` 19.0.1.35.0: القوالب من وحدة واتساب (`inbox.whatsapp`)، وتيك توك (`inbox.tiktok`) والفريق (`inbox.team`) وحدتان
  مستقلتان. الترحيل لا يوقف الترقية، لكن بوابة الكتالوج في الـcontrol plane ترفض الإصدار لأنه يحذف `inbox.templates` من تطبيق
  `inbox`: `assertCatalogCompatible` (القاعدة 2) عند حزمة منشورة متاحة تسمّي المفتاح (ومنها حزمة `inbox` المزروعة) أو اشتراك
  `active` أو `past_due` أو `trialing` مفتوح له، و`assertReleaseCompatible` عند اشتراك مصدر فوترة لم ينتهِ وفيه سطر للتطبيق.
  يخرج `catalog-sync` بـ`catalog_feature_removed` داخل نافذة الصيانة بعد ترقية عميل الكناري وحده (أو كل العملاء إن قلّوا عن اثنين)، فيتراجع الإصدار كله، ولا تجاوز
  لذلك ([أمر الإصدار](../deploy/release/README.md)). ولا تغطي البوابتان مساحة مصدرها `manual`: استحقاقها المخزّن يبقى فيه
  `inbox.templates: true`، وإعادة تسليم المراجعة نفسها لا تجتاز التحقق. يعالجها منح يدوي جديد بعد الإصدار، وهو يفتح أيضًا
  `inbox.tiktok` و`inbox.team`.

  أثر الترقية بحسب حال العميل قبلها:

  - الرسائل مفعّلة ويستخدم تيك توك أو الفريق: تبقى الوحدة المستخدمة.
  - الرسائل مفعّلة ولا يستخدم إحداهما: تُغلق حتى تصل سياسة جديدة أو يفعّلها المشغّل.
  - واتساب مفعّل والقوالب مغلقة: يكسب إدارة القوالب. العكس: يفقد قراءة القوالب.
  - سياسة توزيع تلقائي محفوظة والأتمتة مغلقة: يبدأ التوزيع، لأن الترحيل يفتح الفريق لمن يستخدمه.
  - واتساب مغلق ومحتفظ بقراءته: يتوقف الاستقبال والإرسال.
  - عميل في تجربة: تتبع كل من السياسة الحالية وسياسة ما بعد التجربة `inbox.enabled` الخاص بها.

  شغّل الاستعلام على قاعدة الـcontrol plane. صفوف `bundle` و`subscription` تمنع الإصدار. صفوف `billing_source` كل اشتراك لم ينتهِ،
  فراجع رموز سطوره على ملف الربط: سطر لتطبيق `inbox` يمنع الإصدار. صفوف `manual` تحتاج منحًا جديدًا بعده.

  ```sql
  SELECT 'bundle' AS kind, b.id::text AS id, NULL AS detail FROM bundle_revisions b
   WHERE b.status = 'published' AND b.available
     AND EXISTS (SELECT 1 FROM jsonb_array_elements(b.selections) item WHERE item -> 'feature_keys' ? 'inbox.templates')
  UNION ALL
  SELECT 'subscription', s.id::text, s.state FROM subscriptions s
    JOIN subscription_revisions r ON r.id = s.applied_revision_id
   WHERE s.state IN ('active', 'past_due', 'trialing')
     AND (r.snapshot #> '{entitlement,features,inbox.templates}' = 'true'::jsonb
          OR EXISTS (SELECT 1 FROM bundle_revisions b CROSS JOIN LATERAL jsonb_array_elements(b.selections) item
                      WHERE r.snapshot -> 'bundle_revision_ids' ? b.id::text AND item -> 'feature_keys' ? 'inbox.templates'))
  UNION ALL
  SELECT 'billing_source', subscription_id::text,
         (SELECT string_agg(line ->> 'product_code', ', ') FROM jsonb_array_elements(snapshot -> 'lines') line)
    FROM billing_source_subscriptions WHERE status <> 'ended'
  UNION ALL
  SELECT 'manual', state.control_tenant_id::text, NULL FROM entitlement_state state
    JOIN entitlement_releases release ON release.id = state.applied_release_id
   WHERE state.source = 'manual' AND state.status <> 'ended'
     AND release.entitlement #> '{features,inbox.templates}' = 'true'::jsonb;
  ```

  إن ظهر صف يمنع الإصدار فلا تبدأ نافذة الصيانة قبل معالجته؛ الإصدار لا يملك تجاوزًا.

- `liwan_hr` 19.0.1.35.0: للموظف طلب تغيير دوام واحد بانتظار القرار. يوقف `pre-refuse-duplicate-pending-requests.py` الترقية
  عند موظف له أكثر من طلب بانتظار القرار ويسمّيه. لا منتج ولا صلاحية إنشاء للطلبات قبل هذا الإصدار، فالمتوقع ألا يظهر صف.
  قاعدة أقدم من 19.0.1.33.0 ليس فيها الجدول، فلا يُشغّل عليها الاستعلام.

  ```sql
  SELECT employee_id, array_agg(id ORDER BY id) AS request_ids
    FROM liwan_hr_shift_request
   WHERE state = 'pending'
   GROUP BY employee_id
  HAVING COUNT(*) > 1
   ORDER BY employee_id;
  ```

  إن ظهر صف فاترك لكل موظف طلبًا واحدًا بانتظار القرار: طبّق البقية أو ارفضها أو اسحبها بالإصدار الحالي قبل الترقية.

- `liwan_integrations_sa` 19.0.1.8.0 مع `liwan_crm` 19.0.1.17.0: كل مفتاح `publishable` يصير مفتاح موقع، وقيمته لا تتغير.
  رقِّ الوحدتين في تشغيل واحد. قبل الإصدار شغّل الاستعلام على كل قاعدة:

  ```sql
  SELECT k.id, k.name, k.active, k.allowed_origins, k.bound_res_id, u.last_used_at
  FROM liwan_integration_key k
  LEFT JOIN liwan_integration_key_usage u ON u.key_id = k.id
  WHERE k.kind = 'publishable'
  ```

  يجب أن يشير `bound_res_id` في كل صف إلى سجل في `crm_lead_intake` وضعه `web_form` وشركته شركة المفتاح. يوقف
  `post-sites-from-web-forms.py` الترقية عند مفتاح استقباله مفقود أو من شركة أخرى أو ليس `web_form`، ويسمّي كل هذه المفاتيح
  برقمها واسمها. ويوقف `end-publishable-keys-site-bound.py` الترقية عند أي مفتاح `publishable` بقي غير مربوط بموقع.

  فحص `end-` في خدمة التكاملات يعمل في محاولة الترقية الأولى فقط، لأن Odoo يكون قد ثبّت إصدار تلك الوحدة، أما فحص CRM فيتكرر
  في كل محاولة. وبعد ترقية توقفت لا يُزال المفتاح المخالف من `/keys` لأنه لم يعد يعرض إلا المفاتيح السرية: احذف بـSQL صف
  `liwan_integration_key` الذي سمّته الرسالة ثم أعد الترقية. حذفه يوقف النموذج الذي يستعمله حتى يُعطى مفتاح موقع جديد.

  الموقع المُرحَّل يأخذ أقل اتصال Turnstile متصل في شركته رقمًا. إن لم يوجد اتصال فلا يأخذ الموقع اتصالًا ويفشل نموذجه في
  التحقق البشري حتى يُربط Turnstile ثم يُختار الاتصال في صفحة الموقع.

  يضيف `post-grant-sites-feature.py` المفتاح `integrations.sites` إلى قوائم السياسة الثلاث المخزنة في ملف المستأجر حيث
  توجد `integrations.enabled`. أي سياسة مخزنة خارجه لا تسمّي `integrations.sites` يجب منحها من جديد، وإلا رُفض كل طلب بمفتاح موقع.

## ما لا نفعله

- لا downgrade migrations. التراجع = استرجاع DB + filestore (`python3 -B -m deploy.backup verify`).
- لا تعديل ترحيل بعد صدور وسمه. الإصلاح = إصدار جديد.

## الإصدارات المدعومة للترقية

الحالي والسابق. CI يرقّي من آخر وسم `release/*` إلى HEAD.


## التحديث المستمر وحدود الصيانة

رفع كود addon وحده لا يعني ترقية قاعدة ولا يثبت أن الإصدار online. التغيير البرمجي الذي لا
يحتاج `-u` أو `-i` قد يمر دون صيانة فقط بعد إثبات توافق العقود والجلسات والكتابات المتزامنة
والأعمال وحالة AI. تغيير المخطط أو بيانات الوحدات أو ترحيل الحالة يحتاج تصنيفًا صريحًا ونافذة
صيانة مناسبة؛ رقم إصدار addon لا يغني عن هذا التصنيف. لا تُشغّل ترقية مخطط على قاعدة تخدمها
نسخة قديمة: أغلق قبول أعمال العميل، صرّف الطلبات والأعمال، اثبت PostgreSQL fencing، خذ DB
وfilestore متسقين، ثم شغّل ترقية Odoo وفحوص الهدف قبل تحويل المسار. تعثر الترحيل يبقي العميل
في الصيانة للمراجعة؛ لا تعاد الترقية العمياء عند إعادة تشغيل المنسق.

إعداد الصيانة التشغيلي مملوك لـ`liwan_platform` ومتاح في `saas` و`non_saas` دون اتصال
بالـcontrol plane. يحدد مشغّل موثوق إشعار الإصدار وهدفه الثابت ونطاقه وموعد دعمه النهائي
والمدة المقاسة. يختار مسؤول العميل المخوّل حجزًا لهذا الإصدار أو يستخدم تفضيله الأسبوعي
لاختيار نافذة مستقبلية صالحة صراحةً. التفضيل ليس تفويضًا دائمًا لكل ترقية. المنطقة الزمنية
IANA للعرض والاختيار؛ الحجز الفعلي UTC، والوقت المحلي المكرر أو غير الموجود بسبب DST يرفض.
مدة النافذة المقبولة 1–1440 دقيقة حدّ هندسي لنافذة يومية، وليست وعد توقف أو أمر قطع عملية
عند نهايتها. لا سياسة إجبارية بعد عدد أيام مخمّن؛ الموعد النهائي والأولوية من إشعار المشغّل.

قبل البدء يعيد المجدول فحص الإصدار المدعوم والموعد والمدة المتبقية والسعة والصلاحيات وCAS،
ويستخدم محرك الإصدار نفسه وإيصال طلب دائم لكل عميل وحجز ومراجعة. يمنع الإلغاء أو التعديل
بعد بدء التنفيذ، وتسجل الأحداث تاريخًا غير قابل للتعديل. بلوغ نهاية النافذة لا يقطع ترحيلًا
جاريًا. تعذر قراءة حجز أثناء ترحيل معطل يظل مسألة استرداد للمشغّل، ولا يسمح بتشغيل كود
Odoo القديم على المخطط الذي قد تغيّر.

ترحيل حالة AI المشتركة له نافذة خدمة معلنة لجميع المتأثرين؛ لا يعد حجز عميل واحد إذنًا
لإيقافها أو البنية المشتركة. يبقى مسار dedicated وnon_saas خاضعًا لنفس إثباتات القبول
والجلسات والملفات والتصريف، دون اشتراط خدمة vendor. صيانة bootstrap الأولية تقاس وتقبل
منفصلة عن تحديث online لنظام مجهّز مسبقًا.

التراجع التوجيهي online يحتاج إثبات أن القديم يفهم كل كتابة جديدة. بعد ترقية مخطط،
الاسترداد يعيد إصدارًا وDB وfilestore متوافقة لنفس العميل وبربط مصدر صريح؛ ليس downgrade.
بعد استئناف كتابات العميل لا تُستعد لقطة سابقة تلقائيًا، لأن ذلك يفقد الكتابات اللاحقة.
راجع [فحوص التحديث المستمر](testing.md#continuous-release-verification) لحدود اختبارات
الوحدات وقبول PostgreSQL/Odoo/HTTP المحلي الاختياري. نجاحها المحلي ليس إذن إطلاق أو ضمان
زمن توقف إنتاجي.

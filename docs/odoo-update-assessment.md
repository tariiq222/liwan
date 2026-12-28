# مرجع تقييم تحديث محرك Odoo

هذا الملف مرجع يُقرأ **قبل** أي قرار تحديث لمحرك Odoo في ليوان: يثبّت منهج القياس،
ونقاط الاشتباك التي يقع فيها الأثر دائمًا، والبوابات الإلزامية قبل الدمج. الحالة الحية
تُقاس ولا تُقرأ من وثيقة؛ جدول اللقطة في آخر الملف تاريخي ولا يُعتمد كوضع راهن.

الوثيقة تخطيطية بالكامل: **لا تُنفّذ تحديثًا، ولا تُجيز دمجًا أو نشرًا.** كل قرار تحديث
يخضع لـ[سياسة تحديث المصادر](UPDATE_POLICY.md) وللمخطط في
[تحديث ليوان والإضافات](superpowers/specs/2026-10-16-liwan-continuous-updates-design.md).

## 1. القاعدة الحاكمة

- اعرض التغييرات وأثرها وانتظر موافقة المالك قبل تحديث أي نسخة مصدر
  ([UPDATE_POLICY.md](UPDATE_POLICY.md)).
- تحديث كود محرك Odoo ضمن 19.0 تصنيفه **مراجعة إصدار**: يمرّ إلى الاستخدام فقط بعد
  إثبات أنه كود متوافق بلا ترقية قاعدة ولا اختلاف جلسات؛ وإلا فهو صيانة عميل.
- ترقية الإصدار الرئيسي (19 ← 20) أو تحويل تخزين كبير مشروع مستقل، ولا وعد بانعدام
  توقف فيه.
- المستودع نظيف قبل أي قياس: لا تحدّث داخل نسخة Odoo تخدم تشغيلًا حيًا.

## 2. كيف تقيس — خمس خطوات قراءة فقط

| # | الخطوة | الأمر/المصدر |
|---|---|---|
| 1 | المحرك المثبت والمحزوم | `git -C /Users/tariq/code/odoo rev-parse HEAD` ومقارنته بـ`deploy/odoo/ODOO_COMMIT` |
| 2 | الفجوة إلى رأس الفرع | واجهة مقارنة GitHub: `https://api.github.com/repos/odoo/odoo/compare/<pin>...<head>` (يُقرأ `ahead_by`) |
| 3 | هل تغيّرت ملفاتنا المرجعية؟ | `https://api.github.com/repos/odoo/odoo/commits?path=<file>&sha=19.0&since=<تاريخ المثبت>` لكل مسار في جدول §4 |
| 4 | هل تغيّرت تواقيع الدوال التي نستبدلها؟ | تنزيل النسخة عند `pin` وعند `head` من `raw.githubusercontent.com` ومقارنة أسطر `def` |
| 5 | هل يلزم `-u`؟ | `git diff --stat <pin> <head> -- '*/__manifest__.py'` — كل رفع نسخة موديول يعني ترقية وحدات |

في هذا الملف، كل مسار يبدأ بـ`odoo/` يشير إلى **مصدر Odoo** في `/Users/tariq/code/odoo`
(للقراءة فقط)، وليس إلى هذا المستودع؛ وبقية المسارات نسبية إلى جذر ليوان.

ملاحظات قياس مثبتة عمليًا:

- نسخة Odoo المحلية shallow؛ لا تعتمد على `git log <pin>..origin/19.0` بعد أن يتقادم
  المرجع المحلي، وقِس من واجهة GitHub أو من نسخة معيّنة معزولة.
- في 19.0 انتقل ORM من `odoo/models.py` إلى `odoo/orm/*`؛ أي مسار مرجعي قديم يعطي 404
  ويُقرأ خطأً كـ«الملف محذوف».
- «دالة مفقودة» في ملف قد تكون في حقيقة الأمر معرّفة في `odoo/orm/models.py` أو
  `mail.thread`؛ تحقّق من مكان التعريف قبل تسجيل كسر.

## 3. محاور الاشتباك الأربعة

الأثر يقع دائمًا في أحد هذه المحاور، والثلاثة الأخيرة فقط تحتاج عملًا:

| المحور | كيف يُقاس | لماذا يهم |
|---|---|---|
| وراثة واجهات Odoo (`inherit_id`/`xpath`) | `grep -rl inherit_id --include=*.xml odoo-addons` | أكبر محور كسر في تحديثات Odoo. لا ينطبق علينا: واجهتنا Nuxt ولا ترث أي قالب Odoo |
| تواقيع ORM الأساسية | مقارنة `create/write/unlink/read/export_data/check_access/_search/_read_group` في `odoo/orm/models.py` | كل استبدالاتنا تستدعي `super()` في النهاية |
| الدوال الداخلية/الخاصة التي نستبدلها | جدول §4 سطرًا بسطر | لا عقد عام يحميها، وتتغير بين الإصلاحات |
| هجرات الوحدات الإلزامية | رفع نسخة الموديول + `migrations/<version>/` | تُشغَّل على بيانات العميل عند `-u`، وقد تكون بيانات محاسبية |

## 4. نقاط الاشتباك الحساسة — الجرد الثابت

كل تحديث يجب أن يفحص هذه الأسطر تحديدًا، بغض النظر عن حجم الفجوة:

**الدوال الداخلية/الخاصة المستبدلة (الأكثر هشاشة):**

- `ir.http._authenticate_explicit` — في [liwan_platform/models/ir_http.py](../odoo-addons/liwan_platform/models/ir_http.py):
  بوابة المنع الافتراضي لكل مسارات Odoo العامة. كسرها يفتح أو يغلق الوصول، فهي أول فحص بعد أي تحديث.
- `res.users._login` — في `liwan_platform/models/res_users.py`.
- `ir.binary._find_record` و`ir.binary._record_to_stream` — في `liwan_platform/models/ir_binary.py`
  و`odoo-addons/liwan_document_service/models/ir_binary.py`؛ الأولى استثناء R9 موثّق في
  [قواعد Odoo](agents/odoo-rules.md) (توسيع token حقول محدودة).
- `discuss.channel._get_or_create_chat` — في `liwan_chat/models/discuss_channel.py`.
- `account.move._is_ready_to_be_sent` — في `liwan_finance/models/account_move.py`: خطاف Odoo الذي يقرر هل يُرسل المستند إلى
  العميل، ونضيف إليه أن مستندًا من بيئة ZATCA أخرى لا يُرسل أبدًا. راجع بعد كل تحديث أن `sale` و`sale_loyalty` و`account_edi`
  ما زالت تعدّ `False` تأجيلًا للإرسال فقط؛ الاختبار `test_a_document_of_another_environment_is_never_ready_to_be_mailed`.
- `project.task._message_post_after_hook` و`_notify_get_recipients` — في `liwan_pmo` و`liwan_tasks`.
- `ir.attachment.read/copy_data/export_data` — في `odoo-addons/liwan_document_service/models/ir_attachment.py`؛
  واجهة ORM عامة لكن حساسة لأنها تحمل قواعد الوصول إلى المستندات.
- `res.users._notify_security_setting_update` و`_check_at_least_one_administrator`،
  والثوابت `SELF_READABLE_FIELDS`/`SELF_WRITEABLE_FIELDS` — في `liwan_api` و`liwan_core`.

**دوال داخلية نستدعيها ولا نستبدلها:**

- `account.move._get_rounded_base_and_tax_lines` و`account.tax._add_tax_details_in_base_line` و`account.tax._export_base_line_extra_tax_data`،
  وشكل الحقل `account.move.line.extra_tax_data` — في `liwan_payments/models/account_move.py` (`_liwan_reversal`): بها يساوي إشعار الدائن
  الجزئي المبلغ المسترد بالضبط. إن غيّر Odoo شكل الحقل تجاهل المبالغ المثبتة بصمت وعاد فرق السنت؛ الاختبار الكاشف
  `test_every_note_totals_what_is_given_back_and_the_last_one_leaves_nothing`.

**سطح التوسيع القاعدي:** نحو **20** موديل Odoo أساسيًا موسّعًا عبر نحو **76** دالة
(الأكثر: `ir.attachment`، `res.users`، `project.task`، `res.company`، ثم `hr.employee`
و`hr.version` و`hr.department` و`project.project`، وأخيرًا `calendar.event` و`discuss.channel`
و`ir.binary` و`ir.http` و`res.partner` و`resource.resource`). الأعداد تُعاد بحساب آلي
عند كل قياس؛ لا تُنسخ من هنا.

**الواجهات:** صفر وراثة لقوالب Odoo (`inherit_id`) في كامل `odoo-addons`، ولا أي `xpath`.
هذا يعني أن تغييرات شاشات Odoo لا تكسر ليوان بنيويًا.

**محور ثانٍ مستقل:** مستودعات OCA المثبتة على فرع 19.0 مدرجة في
[deploy/oca-addons.json](../deploy/oca-addons.json) (والتفاصيل في [oca-addons.md](oca-addons.md))،
وإضافة `base_tier_validation` منسوخة داخل المستودع ولها مسار تحديث مستقل. المحرك وOCA
يتحركان في خطوة واحدة، وإلا ظهر تعارض سلوكي بين الإضافة ورأس الفرع.

## 5. البوابات الإلزامية قبل أي دمج

1. **بوابة الترقية** ([deploy/ci/upgrade.sh](../deploy/ci/upgrade.sh)): تثبيت الإصدار السابق،
   ثم `-u base` (كل الوحدات المثبتة، ومنها وحدات Odoo وOCA) مع `-i` لوحدات الإصدار،
   ثم فحص ما بعد الترقية
   ([deploy/odoo/upgrade_smoke.py](../deploy/odoo/upgrade_smoke.py)) مع مصافي
   `tools/upgrade_baseline.py` و`tools/upgrade_log_guard.py`.
2. **قاعدة scratch**: كل ترقية تُجرَّب على قاعدة معزولة. لا اختبار على `odoo19`
   ولا على قاعدة عميل، وقاعدة `liwan_dev` ليست دليل إنتاج.
3. **الفحوص المعتادة**: `npm test`، `python3 -B tools/arch_policy.py --base main`،
   `python3 -B tools/git_policy.py --base main`، واختبارات Odoo لكل إضافة تتغيّر، ثم
   مراجعة `odoo-reviewer` لأي تغيير في الإضافات أو العقود.
4. **هجرات البيانات**: أي رفع نسخة موديول بلا فحص هجرته يُعد تحديثًا غير مُتحقَّق منه،
   حتى لو كانت الفجوة كوميتات إصلاح فقط.
5. **لا دمج ولا نشر** إلا بترخيص المالك لذلك الإجراء تحديدًا.

## 6. تصنيف نطاق التحديث

| النطاق | التصنيف | ما يلزم قبل القرار |
|---|---|---|
| كوميتات إصلاح داخل 19.0 بلا رفع نسخة موديول | مراجعة إصدار | فحص التواقيع + بوابة الترقية على scratch |
| كوميتات داخل 19.0 مع رفع نسخة موديول أو هجرة | صيانة عميل | كل ما سبق + قياس زمن الترقية والأقفال + فحص الهجرة على بيانات مماثلة |
| تغيير في الدوال الداخلية المذكورة في §4 | صيانة عميل | إثبات سلوكي لكل نقطة، لا فحص تواقيع فقط |
| تحريك مستودعات OCA | صيانة عميل | خطوة واحدة مع المحرك + قبول كامل للوظائف المعنية |
| ترقية الإصدار الرئيسي إلى 20 | مشروع مستقل | خطة ترحيل مستقلة، ولا وعد بانعدام توقف |
| تغيير مجهول الأثر أو بلا دليل توافق | محجوب | لا يُحوَّل إلى مسموح بالتخمين |

## 7. لقطة القياس — 2026-10-20 (تاريخية)

قِيست في 2026-10-20 قراءةً فقط، ولم يُنفَّذ تحديث. هذه الأرقام نقطة انطلاق للمقارنة،
لا وصفًا للوضع الراهن.

| القياس | القيمة |
|---|---|
| المحرك المثبت | `34eed49d` بتاريخ 2026-09-03 (Odoo 19.0) |
| رأس فرع 19.0 عند القياس | `0faf35b5` بتاريخ 2026-10-19 |
| الفجوة | **816** كوميت (`ahead_by`) |
| المراجع المحلي `origin/19.0` | `2ea452d0` بتاريخ 2026-09-15 — متقادم، لا يُقاس منه |
| وراثة قوالب Odoo | **صفر** من 70 ملف XML |
| تواقيع ORM الأساسية | مطابقة؛ `odoo/orm/models.py` تغيّر 23 سطرًا، `fields/environments/decorators` بلا تغيير |
| رفع نسخ الموديولات في المدى المفحوص | `l10n_sa` 2.2 ← 2.3، ووحدات `l10n_gf/gp/mq/re/yt` جديدة، وسطر أمني في `base_import` |
| هجرة بيانات إلزامية | `l10n_sa` 2.3: إعادة تسمية وسوم على `account_account_tag` ثم حذف وسوم ضريبية وإعادة تحميل المخطط السعودي |
| ملفات أساسية تغيّرت ونلمسها | `project_task` (6)، `hr_employee` (7)، `project_project` (2)، `hr_version` (1)، `res_users` (1)، `discuss_channel_member`؛ و`mail_thread` متطابق |
| تغيّرات سلوكية تستحق مراجعة | `hr.employee`/`hr.employee.public` `_order` أصبح `'name, id'`، و`hr.version._get_hr_responsible_domain` يعيد domain كقائمة لا نصًّا |
| ZATCA | `_l10n_sa_ready_to_submit_einvoices` و`l10n_sa_latest_submission_hash` ما زالتا موجودتين؛ أُضيف `.sudo()` على كتابتين |

الخلاصة المقاسة حينها: لا عقد مكسور في القفزة، لكن الأثر غير معدوم لأن الترقية تحمل
هجرة بيانات محاسبية سعودية وترقية وحدات إلزامية.

## 8. قائمة فحص ما بعد أي تحديث

1. `ir.http._authenticate_explicit`: المسارات العامة ما زالت 404 والمسموح يعمل.
2. تسجيل الدخول والجلسة و`res.users._login`.
3. تسليم المرفقات والمستندات (`ir.binary`, `ir.attachment`).
4. إشعارات المهام والرسائل (`_message_post_after_hook`, `_notify_get_recipients`).
5. المالية السعودية: تحميل المخطط، وسوم الضرائب، ومسار ZATCA في وضع sandbox.
6. الموارد البشرية بعد `-u`: الموظفون والإصدارات والإجازات.
7. محور OCA: الوظائف المبنية على `dms` و`mis-builder` و`server-ux` و`base_tier_validation`.
8. بوابة المنع في الحافة ([deploy/shared/guard.mjs](../deploy/shared/guard.mjs)) مقابل سلوك Odoo بعد التحديث.

## 9. Local workarounds over Odoo

Entries 1 and 2 live in [deploy/security/odoo_secure.py](../deploy/security/odoo_secure.py), which every start of the image
goes through (`deploy/odoo/entrypoint.sh`); `odoo-bin` run directly gets neither. Their tests are in
[deploy/security/test_odoo_secure.py](../deploy/security/test_odoo_secure.py). Entries 3 to 14 are addon code. Check this list before and after updating
Odoo or pypdf. An entry is deleted with its code, its tests and its README paragraph.

| # | Workaround | Check before or after updating Odoo or pypdf | Delete when |
|---|---|---|---|
| 1 | PDF trailer `/ID` (added 2026-12-23): wraps `OdooPdfFileWriter._set_id` in `odoo/tools/pdf/__init__.py`. Odoo stores the identifier in `self._ID`; pypdf 7.2.0 renamed it to `_file_identifiers`, so `convert_to_pdfa()` (ZATCA, Factur-X) wrote no `/ID`. | Read `_set_id` on the target commit and the pypdf pins in Odoo's `requirements.txt`. Run `test_odoo_secure.py` with the new versions: `test_stock_odoo_still_writes_no_trailer_id` fails once stock Odoo writes `/ID`. Checked 2026-12-23: the 19.0 branch still assigns `self._ID` and its requirements never go above PyPDF 5.4.0. | Odoo or pypdf changes this: stock `convert_to_pdfa()` writes `/ID` on the pinned pypdf. Remove the code and follow Odoo. |
| 2 | Bounded decompressor: after importing Odoo, restores `pypdf.filters.decompress`, which `odoo/tools/pdf/__init__.py` replaces with an unbounded one. | Read that assignment on the target commit and check that pypdf still has `filters.decompress` and limits its output. Run `test_restores_pypdf_bounded_decompressor_after_real_odoo_import`. | Stock Odoo no longer replaces the function, or replaces it with a bounded one. |
| 3 | Outstanding account of a branch payment (added 2026-12-24): `_get_outstanding_account` in [account_payment.py](../odoo-addons/liwan_finance/models/account_payment.py). Stock switches `allowed_company_ids` to the root company to read the chart, so a user who is a member of the branch only got 403 on a payment whose method line names no account. | Read `account.payment._get_outstanding_account` on the target commit; `tools/test_odoo_override_signatures.py` fails when it changes. Run `test_stock_still_switches_to_the_root_company` in [test_finance_branch_payments.py](../odoo-addons/liwan_finance/tests/test_finance_branch_payments.py): it fails once stock resolves the account without the root membership. | Stock resolves the account for a branch-only user. Remove the override and its canary test; keep the payment tests. |
| 4 | Booked customer of a contact's documents (added 2026-12-24): `ResPartner._liwan_contacts_left` in [liwan_finance/models/res_partner.py](../odoo-addons/liwan_finance/models/res_partner.py) addresses the invoices, bills, credit notes and receipts of a contact that leaves its customer to that customer. Stock keeps the booked customer in `commercial_partner_id`, but `_add_invoice_config_vals` (`account_edi_ubl_cii/models/account_edi_xml_ubl_20.py:153`) takes the ZATCA buyer from `partner_id` at sending time and `_get_party_node` (`l10n_sa_edi/models/account_edi_xml_ubl_21_zatca.py:272-303`) prints the name and VAT number of its present company. | Read both methods, the `skip_readonly_check`, `skip_invoice_sync` and `skip_is_manually_modified` context keys of `account.move.write`, and the stored fields that depend on `account.move.partner_id` (`BOOKED_MOVE_FIELDS`). Run `test_finance_contact_moves.py`: `test_canary_stock_still_names_the_present_company` fails once stock names the booked customer, and `test_posted_documents_change_only_their_address` fails when a new stored field follows the partner. | Stock builds the buyer from the booked customer. The invoice PDF and the payment reminders read `partner_id` too: check that they name the booked customer before removing the code. |
| 5 | Customer of a gateway payment and of a note (added 2026-12-25): `PaymentTransaction._create_payment` in [liwan_payments/models/payment_transaction.py](../odoo-addons/liwan_payments/models/payment_transaction.py) books a payment or a refund on the customer of the invoices it settles, else of the payment it gives back, else of its online orders, and a refund on the receivable account of the payment it gives back, not on the customer's present one; `AccountMove._liwan_note_values` in [liwan_payments/models/account_move.py](../odoo-addons/liwan_payments/models/account_move.py) addresses a credit or debit note to the customer its original is booked on. Stock `_create_payment` (`account_payment/models/payment_transaction.py:154`) takes the present company of `partner_id`, which `_create_child_transaction` copies from the payer, and the stock note wizards copy the contact, whose present company the note is booked on. | Read `_create_payment`, `_create_child_transaction` and `account.move._compute_commercial_partner_id` on the target commit; `tools/test_odoo_override_signatures.py` fails when `_create_payment` changes. Run [test_statement_attribution_attacks.py](../odoo-addons/liwan_payments/tests/test_statement_attribution_attacks.py): `test_canary_stock_still_books_a_payment_on_the_present_customer` and `test_canary_stock_still_books_a_note_on_the_present_customer` fail once stock books them on the right customer without the code. | Each half on its own: stock books a payment and a refund on the customer of what they settle or give back (remove the override), stock books a note on the customer of its original (remove `_liwan_note_values` and its `create`). Remove its canary and follow Odoo; keep the behaviour tests. |
| 6 | Sign of box 2 of the Saudi VAT return (added 2026-12-25): `SALES_BOX_WITHOUT_MINUS` in [vat_return.py](../odoo-addons/liwan_finance/models/vat_return.py). Stock writes the box 2 formula (private healthcare, private education, first house to citizens) as `2(B)` while the other sales boxes start with a minus, so its sales came out negative and box 6 was short by twice their amount. | Read `tax_report_line_ph_pe_fh_base` in `addons/l10n_sa/data/account_tax_report_data.xml` on the target commit. Run `test_stock_box_2_still_lacks_the_minus` in [test_finance_vat_return.py](../odoo-addons/liwan_finance/tests/test_finance_vat_return.py): it fails once stock changes the formula. The figure stays right in both cases. | Stock writes `-2(B)`. Remove the constant, its condition in `_liwan_tag_sign`, the class docstring clause, the canary test, `test_box_2_keeps_its_sign_once_stock_adds_the_minus` and the README sentence; keep the box 2 tests. |
| 7 | Values of a failed SQL statement in the log (added 2026-12-25): [liwan_platform/sql_error_log.py](../odoo-addons/liwan_platform/sql_error_log.py), installed by `post_load`. Stock `Cursor.execute` (`odoo/sql_db.py:443`) logs the statement with its values filled in and the error text, whose DETAIL line repeats the row; tracebacks, `odoo.http`, `odoo.schema` and cron lines repeat that text. `StatementLogFilter` keeps the verb, table and column names of the statement; `SafeLogRecordFactory` replaces the exact texts of the error in the records of every logger. `before_send` in [error_reporting.py](../odoo-addons/liwan_platform/error_reporting.py) applies the same rule to a Sentry event. Still open: in an upgrade, a statement that fails in an addon loaded before `liwan_platform` is logged as stock logs it; an exception nobody catches in `odoo shell` is printed to stderr by Python; PostgreSQL's own log keeps the primary message, which can quote a value ([what the database log keeps](../deploy/OPERATIONS.md#what-the-database-log-keeps)). | Read `Cursor.execute` on the target commit (the filter reads the statement and the error from the two arguments of its ERROR line) and `init_logger` in `odoo/netsvc.py`: it compares the record factory with its own class, so a second call after the addon is loaded would put the stock factory back. Run [test_sql_error_log.py](../odoo-addons/liwan_platform/tests/test_sql_error_log.py): `test_canary_stock_still_logs_the_values` fails once stock logs no values, with one message per part. | Stock logs neither the values of the statement nor the DETAIL line, in tracebacks too. Remove the module, its installation, `clean_driver_text` in `error_reporting.py` if Sentry events are clean without it, and the canary; keep the behaviour tests. |
| 8 | Branch identity after a restore (added 2026-12-25): `_liwan_take_root_identity` in [res_company.py](../odoo-addons/liwan_core/models/res_company.py), called from `write` when a company becomes active. Stock's `res.company.write` copies a root-delegated field to the active branches only, so an archived branch keeps the VAT number and country its root had. | Read the branch search in `res.company.write` of `odoo/addons/base/models/res_company.py` on the target commit. Run `test_canary_base_skips_archived_branches_on_a_delegated_write` in [test_branch_identity.py](../odoo-addons/liwan_core/tests/test_branch_identity.py): it fails once stock copies to archived branches. | Stock copies a delegated field to archived branches. Remove the call in `write` and the canary test, and let `_liwan_copy_root_identity` search archived branches too. |
| 9 | Invoice of an online payment (added 2026-12-25): `PaymentTransaction._send_invoice` in [liwan_payments_notify/models/invoice_mail.py](../odoo-addons/liwan_payments_notify/models/invoice_mail.py) replaces the stock method without `super()`, and `AccountMove.button_draft` in the same file extends stock's to cancel the mail queued here that has not left and to clear the sent flag. Stock (`sale/models/payment_transaction.py:151`) marks the invoice sent, then builds stock mail, which `liwan_notify` cancels (owner decision 2026-12-06), so the customer got nothing; without ZATCA its Factur-X export also raises (`account_edi_cii.py:686` reads a field Community does not have) and ends the whole cron run. | Read `_send_invoice`, its callers `_post_process` and `_cron_send_invoice`, `account.move._is_ready_to_be_sent` and `account.move.button_draft` on the target commit; `tools/test_odoo_override_signatures.py` fails when `_send_invoice` changes. Run [test_invoice_mail.py](../odoo-addons/liwan_payments_notify/tests/test_invoice_mail.py): `test_canary_the_stock_cron_still_sends_through_the_override` fails once stock mails these invoices another way, and `test_canary_stock_still_marks_an_invoice_sent_before_it_builds_its_own_mail` fails once stock no longer does. | The block of stock mail is lifted. Remove the `_send_invoice` and `button_draft` overrides, the mail template and both canaries, and decide what then fills the mail hooks of [liwan_payments/models/account_move.py](../odoo-addons/liwan_payments/models/account_move.py), which are open to other callers; keep the acceptance tests that still describe the mail the customer gets. |
| 10 | Seller of a ZATCA document (added 2026-12-26): [zatca_seller.py](../odoo-addons/liwan_finance/models/zatca_seller.py) names the head office with the branch, and the commercial registration when the company filled in no other identifier, in the XML, the QR code and the print, shortens the free text of a certificate request to 64 bytes, and reads the QR code of every accepted document from the XML ZATCA accepted. Stock names the company of the document alone, prints and sends no registration, refuses a longer value, and builds the QR code of an accepted simplified invoice again from the present data (it reads the stored one for a standard invoice only), so a rename or, outside the sandbox, the next document of the journal changed it. The overrides are `_get_party_node` (supplier only), `res.company._compute_display_name` under a context key that `account.move._compute_qr_code_str` and `account.journal._l10n_sa_prepare_compliance_xml` set, and `_l10n_sa_get_csr_vals`; [report_invoice.xml](../odoo-addons/liwan_finance/views/report_invoice.xml) sets the stock slot `additional_address_sa` and the name in `web.external_layout_standard` for sale documents only. | Read those methods, `_l10n_sa_get_qr_code` and the two stock templates on the target commit; `tools/test_odoo_override_signatures.py` fails when an overridden method changes. Run [test_zatca_seller.py](../odoo-addons/liwan_finance/tests/test_zatca_seller.py): `test_canary_stock_still_names_the_company_of_the_document_alone_in_the_xml`, `test_canary_stock_still_writes_the_display_name_of_the_company_in_the_first_qr_tag`, `test_canary_stock_still_writes_the_display_name_of_the_company_in_the_compliance_files`, `test_canary_stock_still_builds_the_qr_code_of_an_accepted_simplified_invoice_again` and `test_canary_stock_still_refuses_a_certificate_value_over_64_bytes` fail once stock changes. | Stock takes the head office name itself. Remove the overrides, the context key, `liwan_establishment_name`, both templates and the canaries; keep the tests that compare the XML, the QR code and the print. Two parts go on their own: the shortening once stock accepts or shortens longer values, and `_liwan_accepted_qr_code` with its use in `_compute_qr_code_str` once stock reads the code of every accepted document from its XML. |
| 11 | A captured payment survives its order (added 2026-12-25): `PaymentTransaction._check_amount_and_confirm_order` and `_invoice_sale_orders` in [liwan_payments/models/payment_receipt.py](../odoo-addons/liwan_payments/models/payment_receipt.py) run stock's confirmation and stock's invoicing, with the posting of what it made, each in a savepoint of its own, `_post_process` there takes the order row first, and `SaleOrder._send_order_confirmation_mail` in [liwan_payments/models/sale_order.py](../odoo-addons/liwan_payments/models/sale_order.py) leaves the e-mail until the savepoint is out. Stock runs both before it creates the payment entry (`sale/models/payment_transaction.py:38-106`, `account_payment/models/payment_transaction.py:95-120`), so a refusal of either rolls the entry back, and it stops retrying after four days (`payment/models/payment_transaction.py:1082`). | Read `_post_process`, `_check_amount_and_confirm_order` and `_invoice_sale_orders` of `sale` and `_post_process` of `account_payment` on the target commit; `tools/test_odoo_override_signatures.py` fails when they change. Run `test_canary_stock_still_loses_the_payment_when_the_invoice_fails` in [test_receipt_always_recorded.py](../odoo-addons/liwan_payments/tests/test_receipt_always_recorded.py): it fails once stock keeps the payment when the invoice fails. | Stock isolates the confirmation and the invoice from the payment entry: remove the two overrides, the mail deferral and the canary, and follow Odoo. Keep the finishing cron while stock's retry has an end. |
| 12 | Link to a ZATCA test environment (added 2026-12-26): `AccountEdiFormat._check_move_configuration` in [zatca_runtime.py](../odoo-addons/liwan_finance/models/zatca_runtime.py) refuses to post a document whose journal is linked to the sandbox or the simulation, unless the operator allows test documents (`LIWAN_ZATCA_TEST_DOCUMENTS`), and `guarded_post` in the same file does not send one that already waits. Stock `_l10n_sa_ready_to_submit_einvoices` (`l10n_sa_edi/models/account_journal.py:106`) only asks whether the journal has a certificate, whichever environment issued it, so a company would issue tax invoices that ZATCA never receives. `account.journal._liwan_zatca_linked` holds the rule. | Read `_l10n_sa_ready_to_submit_einvoices` and `account.edi.format._check_move_configuration` on the target commit; `tools/test_odoo_override_signatures.py` fails when the second changes. Run `test_canary_stock_counts_a_test_link_as_ready` in [test_zatca_test_link.py](../odoo-addons/liwan_finance/tests/test_zatca_test_link.py): it fails once stock no longer counts a test link. | Stock tells a test link from a production one. Remove the override, the check in `guarded_post` and the canary, and let `_liwan_zatca_linked` follow stock; keep the acceptance tests and the operator variable if test installations still need it. |
| 13 | Free code of a new sales journal (added 2026-12-26): `_get_next_journal_default_code` and `copy_data` of [account_journal.py](../odoo-addons/liwan_finance/models/account_journal.py) take a code that is free in the whole establishment. Stock (`account/models/account_journal.py:884` and `:736`) looks in the company of the journal only, and `_get_starting_sequence` numbers the documents after the code, so two branches of one taxpayer would issue the same numbers. The rule itself is [sale_codes.py](../odoo-addons/liwan_finance/models/sale_codes.py), which copies the note prefixes `R` and `D`, the year between slashes after the code (`/2026/`, `/25-26/`) and the size of the code from stock. | Read both methods, `_get_starting_sequence` of `account` and `account_debit_note` and the size of `account.journal.code` on the target commit; `tools/test_odoo_override_signatures.py` fails when the first changes. Run `test_canary_stock_still_offers_a_code_of_a_sister_branch`, `test_canary_stock_still_numbers_the_notes_this_way` and `test_a_code_with_a_slash_is_read_whole` in [test_finance_sale_journal_codes.py](../odoo-addons/liwan_finance/tests/test_finance_sale_journal_codes.py). | Stock keeps the numbers of a taxpayer's branches apart. Remove both overrides and the first canary, and with them the rule, its index and its constraint if stock refuses a taken code too; keep the acceptance tests. |
| 14 | Record rule of one integration key (added 2026-12-27): `_eval_context` and `_compute_domain_context_values` in [ir_rule.py](../odoo-addons/liwan_helpdesk/models/ir_rule.py) give the record rules the customer of the authenticated helpdesk key and add the company and the customer to the cache key of the computed domain. Stock evaluates a rule with an empty context and caches its domain per user and company only (`odoo/addons/base/models/ir_rule.py:39` and `:175`), so two keys of one company, which run as the same machine user, would share one domain and read each other's customer. | Read `_eval_context`, `_compute_domain_context_values` and the `ormcache` of `_compute_domain` on the target commit; `tools/test_odoo_override_signatures.py` fails when the first two change. Run `IntakeSharedCustomerTest` in [test_helpdesk_intake.py](../odoo-addons/liwan_helpdesk/tests/test_helpdesk_intake.py): `test_canary_stock_rules_still_know_nothing_of_the_key` fails once stock hands a rule more than the user and the companies or changes the cache keys. | Stock lets a rule read a trusted value of the request and keeps it in the cache key. Remove both overrides and the canary, and write the two contact rules of `helpdesk_rules.xml` on stock's value; keep the acceptance tests. |
| 15 | Journal of a branch invoice (added 2026-12-25): `_search_default_journal` in [account_move.py](../odoo-addons/liwan_finance/models/account_move.py), with the public `copy_data` for reversals, debit notes and recurring copies. Stock matches the journals of the parent companies too, so an invoice of a branch could be recorded in a journal its own staff cannot read. | Read `account.move._search_default_journal` and `copy_data` on the target commit; `tools/test_odoo_override_signatures.py` fails when the first changes. Run `test_stock_still_picks_a_parent_journal` in [test_finance_branch_journals.py](../odoo-addons/liwan_finance/tests/test_finance_branch_journals.py): it fails once stock renames the method or stops giving a branch its parent's journal. | Stock gives a branch invoice, and every copy of one, a journal of the branch itself or refuses. Remove both overrides and the canary test; keep the other tests. |

### ZATCA buyer gate (added 2026-12-24)

- **Workaround:** `_liwan_buyer_error` in [zatca_runtime.py](../odoo-addons/liwan_finance/models/zatca_runtime.py) refuses to send a
  document whose contact now belongs to another customer than the booked one, and a credit or debit note booked on another customer than
  the document it corrects. Stock names `invoice.partner_id` and its present commercial partner as the buyer
  (`_add_invoice_config_vals` in `account_edi_ubl_cii/models/account_edi_xml_ubl_20.py`, `_get_party_node` in
  `l10n_sa_edi/models/account_edi_xml_ubl_21_zatca.py`), and its note wizards book the note on the contact's present customer.
- **Check before or after updating Odoo:** read both methods on the target commit and run `TestFinanceZatcaChangedBuyer`.
  `test_stock_still_names_the_present_customer_of_the_contact_to_zatca` fails once stock names the booked customer; the first assertion of
  `test_a_note_booked_on_the_new_customer_of_the_contact_is_blocked_until_it_is_booked_on_the_original_one` fails once stock books a note
  on the customer of its original document.
- **Delete when:** stock names the booked customer (remove the check of the present customer), and stock books a note on the original's
  customer (remove the check of the original). Remove each check with its texts, tests and README sentence, and follow Odoo.

## 10. حدود هذا المرجع

- لا تحديث تجريبي مُنفَّذ: الاستنتاج مبني على فرق الشجرة والتواقيع، لا على تشغيل ترقية.
- أرقام §7 لقطة واحدة بتاريخها؛ أي قرار لاحق يعيد خطوات §2.
- أي تقييم آلي إضافي (مثل Jev) مرجع تقريبي يُسجَّل بتكلفته ونتيجته، ولا يُستبدل به
  القراءة الفعلية للفروق.

# Odoo sizing for the production application server

هذه الصفحة تسجّل **حساب** حجم Odoo وPostgreSQL وpgbouncer على خادم التطبيق
الإنتاجي، لا تُعيد كتابة الأرقام يدويًا. الأرقام تأتي من `deploy/odoo_sizing.py`
(دالة `compute`) ويُطبَّق حدّ الحاوية عبر `deploy/stack/compose.yml`،
والاختبار `deploy/test_odoo_sizing.py` يفشل إذا تباعدت الصفحة أو الـoverride عن
الحساب.

**كيف تصل أرقام العمال إلى Odoo:** مسار الإنتاج هو الحزمة المشتركة، ومشغّل
النظام المشترك (`deploy/shared/launch_odoo.py`) يقبل خيارات الدور العامة فقط
ويرفض أي خيار سطر أوامر آخر؛ لذلك لا يضع `deploy/stack/compose.yml`
أمر `command` لخدمة odoo، بل يُترك الحجم لملف الإعداد. تُولَّد أسطر `[options]`
ثم تُستبدل بها مفاتيح التحجيم في قسم `[options]` من ملف الإعداد الخارجي السري
(خارج المستودع) قبل الإقلاع. عدّل كل مفتاح موجود في مكانه وأضف المفاتيح الغائبة فقط؛
قالب الإعداد المشترك يحمل أصلًا `workers = 2` وبوابة التشغيل ترفض المفتاح المكرّر.

```sh
python3 -B deploy/odoo_sizing.py --render odoo
# أو للمراجعة فقط، مع كل الثوابت والفحوص:
python3 -B deploy/odoo_sizing.py --render json
```

بوّابة التشغيل `deploy/shared/validate_odoo_config.py` تقرأ ذلك الملف وترفض
الإقلاع إذا كانت ميزانية العمال ناقصة أو غير متسقة: عدد عمال أكبر من اثنين بلا
`db_maxconn` وحدود ذاكرة يُرفض، والافتراضي 64 اتصالًا لكل عملية يُرفض، وزوج
الذاكرة المقلوب يُرفض. الشكل المحلي الصغير (عاملان بلا ميزانية) مقبول لسبب
محسوب: `(2 + 2) × 64 = 256` اتصالًا تبقى داخل `max_connections = 318` التي
تحجزها الخطة، بينما `(9 + 2) × 64 = 704` تتجاوزها، ويُثبت
`test_the_unsized_local_shape_is_bounded_by_the_same_pool_the_plan_reserves`
هذا الحساب. الاختبار
`test_the_validator_passes_the_rendered_production_fragment` يثبت أن الأسطر
المولَّدة يمرّرها بوّابة التشغيل.

| البند | القيمة |
| --- | --- |
| الخادم | Oracle A1.Flex في جدة، 4 OCPU، 24 GB (24576 MiB) |
| العملاء المستهدفون | 40 عميلًا في المجمع الواحد (LIWAN_TENANT_CAPACITY)، ومجمعات أخرى على خوادم لاحقة |
| سياسة قاعدة البيانات | قاعدة بيانات لكل عميل (بلا تغيير) |
| التوسع لاحقًا | توزيع العملاء على عدة خوادم تطبيق (sharding)، لا تكبير خادم واحد |

## 1. الأرقام الناتجة

```
workers = 9
max_cron_threads = 2
db_maxconn = 8
db_maxconn_gevent = 8
limit_memory_soft = 671088640
limit_memory_hard = 838860800
```

| المكوّن | القيمة | من أين |
| --- | --- | --- |
| `workers` | 9 | صيغة Odoo الموثّقة: `2 × OCPU + 1`، ولا يتجاوزها سقف الذاكرة |
| `max_cron_threads` | 2 | خيطا cron يفصلان المهام المجدولة عن طلبات المستخدمين |
| `db_maxconn` | 8 | اتصالات لكل عملية Odoo؛ الافتراضي في Odoo 64 يُفرط في حجز الاتصالات |
| `db_maxconn_gevent` | 8 | حوض عملية gevent (websocket): اتصال `LISTEN imbus` دائم + 7 للعمل. Odoo يعود إلى `db_maxconn` إن لم يُضبط |
| `limit_memory_soft` | 640 MiB | عامل يتجاوزه يُعاد تدويره بأمان |
| `limit_memory_hard` | 800 MiB | سقف العملية قبل أن تصبح خطرًا على الخادم |
| اتصالات عملاء Odoo | 96 | `(9 + 2) × 8 + 8` |
| `pgbouncer max_client_conn` | `140` | `96 × 1.25 + 20` مرفوعًا إلى مضاعف 10 |
| `pgbouncer max_db_connections` | `110` | سقف الذاكرة المتبقية بعد حجز اتصالات خدمة AI (المطلوب `40 × 2 + 96` ثم يُقصّ إلى 110) |
| `pgbouncer default_pool_size` | `2` | `110 ÷ 40` لكل قاعدة |
| `pgbouncer reserve_pool_size` | `2` | `2 ÷ 4` بحد أدنى 2 |
| `pgbouncer pool_mode` | `transaction` | الوضع الذي يسمح بعملاء أكثر من backends، لقواعد العملاء |
| `pgbouncer` قاعدة `postgres` | `session`، حوض 3 | `LISTEN imbus` و`cron_trigger` تحتاج جلسة دائمة: اتصال gevent + خيطا cron |
| اتصالات خدمة AI | 160 | `32 حوضًا × 5` في عملية واحدة (`MAX_STATE_CONNECTIONS`)، مباشرة إلى PostgreSQL |
| PostgreSQL `max_connections` | `421` | `110 + 3 جلسات + 160 AI + 20 محجوزة + 128 هامش` |
| PostgreSQL `shared_buffers` | 6GB | ربع ذاكرة الخادم تقريبًا (العُرف المتّبع) |
| فاصل الذاكرة المتبقي | 1024 MiB | احتياط إلزامي للخادم بعد كل البنود |

## 2. حساب الذاكرة

كل بند يُحجز بأقصى حالته، لا بمتوسطه، حتى لا يتحول خطأ قياس إلى قتل عملية
بنفاد الذاكرة.

| البند | MiB |
| --- | --- |
| نظام التشغيل وDocker وpage cache | 2048 |
| PostgreSQL shared buffers | 6144 |
| PostgreSQL 421 backendًا × 10 MiB | 4210 |
| 9 عمال HTTP × 800 MiB | 7200 |
| خيطا cron × 800 MiB | 1600 |
| عملية gevent واحدة × 800 MiB | 800 |
| خادم Nuxt | 1024 |
| guard والحافة وAI في وضع الخمول | 512 |
| **المجموع المحجوز** | **23538** |
| **المتبقي من 24576** | **1038** |

المتبقي (1038 MiB) أكبر من الاحتياط الإلزامي (1024 MiB) بهامش ضيّق، لذلك يمرّ التخطيط.
الاختبار `test_total_reservation_fits_the_box_with_headroom` يفرض هذا الشرط،
و`test_a_memory_tight_box_shrinks_workers_instead_of_overcommitting` يثبت أن
خادمًا أصغر يُنقص عدد العمال بدل تجاوز الذاكرة.

## 3. سلسلة الاتصالات

السلسلة تُفحص كسلسلة واحدة، لا كأرقام منفصلة:

```
(9 workers + 2 cron) × 8 + 8 gevent  =  96  اتصال عميل Odoo
96 × 1.25 + 20                       = 140  pgbouncer max_client_conn   (96 ≤ 140)
حوض pgbouncer بعد حجز AI             = 110  pgbouncer max_db_connections
110 + 3 جلسات + 160 AI + 20 + 128    = 421  PostgreSQL max_connections
```

القواعد المفروضة في `compute()`:

- `connections_fit_pgbouncer`: اتصالات Odoo لا تتجاوز حد عملاء pgbouncer، وإلا
  توقف العمال عند أول ذروة.
- `pgbouncer_fits_postgres`: اتصالات pgbouncer الخلفية + المحجوزة + الهامش تساوي
  `max_connections` بالضبط، فلا يُحجز رقم لا يُستخدم ولا يُتجاهل رقم.
- `memory_fits_box`: مجموع الخطة + الاحتياط ≤ ذاكرة الخادم.
- `workers_within_cpu_formula`: العمال لا يتجاوزون صيغة Odoo للأقراص المتاحة.

عملية gevent (websocket) تبدأها Odoo 19 في وضع prefork إلى جانب العمال وcron
(`odoo/service/server.py:944-948`). فرضية مسمّاة: بلا `limit_memory_hard_gevent` يعود
سقف ذاكرتها إلى `limit_memory_hard`، فتُحجز بـ800 MiB وتدخل في سقف حاوية Odoo.
حوضها `db_maxconn_gevent` يُضبط صراحة (وإلا استعملت `db_maxconn`، `odoo/sql_db.py:823`)،
وفيه اتصال `LISTEN imbus` الدائم (`addons/bus/models/bus.py:240`).

خدمة AI تتصل بـPostgreSQL مباشرة لا عبر pgbouncer، وأسوأ حالة لعملية واحدة
`MAX_STATE_CONNECTIONS = 160` في `apps/ai-service`؛ القيمة منسوخة في
`AI_STATE_CONNECTIONS_PER_PROCESS` ويقرأ الاختبار ملف الخدمة فيفشل عند أي تباعد.
مهمة التنظيف المجدولة (`liwan_ai_service.cleanup`) تبني أحواضها الخاصة أيضًا لكنها
خارج الافتراض (`AI_STATE_PROCESSES = 1`): عدّها (2) يُنزل الخطة إلى 8 عمال و15 عميلًا.
قرار المالك (2026-12-07): تبقى مهمة التنظيف خارج الخطة الآن، وتستعير هامش الاتصالات وقت تشغيلها.

الهامش (128) هو ضعف حمولة عملية Odoo الافتراضية (64)، فيتحمل إعادة تشغيل عملية
أو خادم تطبيق ثانٍ دون رفض اتصال. الاختبار
`test_raising_db_maxconn_past_the_budget_is_refused` يثبت أن رفع `db_maxconn`
إلى 64 (افتراضي Odoo) يُرفض بدل أن يُنتج خطة تُسقط الاتصالات.

## 4. الفرضيات وما يغيّرها

| الفرضية | القيمة | ما يغيّرها |
| --- | --- | --- |
| عدد العملاء | 40 | سعة المجمع الواحدة (`LIWAN_TENANT_CAPACITY`)؛ رفعها يحتاج قياس staging |
| ذروة العامل | 800 MiB | قياس فعلي على staging بعد أول 10 عملاء |
| مساحة PostgreSQL للـbackend | 10 MiB | قياس فعلي عند الحمل |
| `shared_buffers` | 6 GiB | تغيير حجم الخادم |
| خادم Nuxt | 1 GiB | قياس فعلي |
| الاحتياط للخادم | 2048 MiB | تغيير صورة النظام |

كل فرضية ثابت مسمّى في `Assumptions`؛ تغييرها يعني إعادة الحساب لا تعديل الأرقام
يدويًا. الصفحة والشيفرة والاختبار تُحدَّث في الالتزام نفسه.

## 5. أهداف الاستمرارية

| الهدف | القيمة | الحالة |
| --- | --- | --- |
| RPO (أقصى فقد بيانات) | ساعة واحدة | نسخ كل ساعة محفوظة 7 أيام، ويومية محفوظة 30 يومًا |
| RTO (أقصى زمن استعادة) | 4 ساعات | الاستعادة تُنفَّذ بطلب من الدعم، لا بواجهة العميل |
| موقع النسخ | الرياض | مشفّرة قبل مغادرة خادم جدة |

الأرقام تُقاس بتمرين `deploy/rpo_rto_drill.py` وسجل تمرين الاستعادة
`python3 -B -m deploy.backup drill`؛ لا تُعلن قبل نجاح تمرين حقيقي.

## 6. pgpouncer: ما لم يُثبَت بعد

قاعدة `postgres` (تُستعمل لـ`LISTEN imbus` و`cron_trigger`) تُخدَم بوضع `session` في
الملف المُركَّب `pgbouncer.ini`، وقواعد العملاء تبقى `transaction`.

الوضع `transaction` مُجرَّب في اختبار دخان على قاعدة scratch
(`deploy/loadtest/results/COMPARISON.md`): قراءات وكتابات وcron تعمل. ما لم يُثبت
بعد هو التوافق العميق — advisory locks بين العمال و`NOTIFY` للمحادثات الحية — تحت
حمل ممتد (soak) على بيئة تمثيلية. حتى يُثبت ذلك، يبقى pgbouncer اختياريًا في
الإنتاج: إن أُغلق، تعمل Odoo مباشرة مع PostgreSQL على نفس الأرقام باستثناء أن
`db_maxconn` يصبح هو حد الاتصالات الفعلي.

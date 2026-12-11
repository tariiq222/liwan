# Odoo sizing for the production application server

هذه الصفحة تسجّل **حساب** حجم Odoo وPostgreSQL وpgbouncer على خادم التطبيق
الإنتاجي، لا تُعيد كتابة الأرقام يدويًا. الأرقام تأتي من `deploy/odoo_sizing.py`
(دالة `compute`) ويُطبَّق حدّ الحاوية عبر `deploy/stack/compose.yml`،
والاختبار `deploy/test_odoo_sizing.py` يفشل إذا تباعدت الصفحة أو الـoverride عن
الحساب. كل أرقام هذه الصفحة حدود وحجوزات **مخطَّطة** من حدود الحاويات، لا قياسات؛ التمرين H12 يقيس الذاكرة الفعلية.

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
الإقلاع إذا كانت ميزانية العمال ناقصة أو غير متسقة: عدد عمال أكبر من تسعة،
أو عمال أكثر من اثنين بلا `db_maxconn` وحدود ذاكرة، والافتراضي 64 اتصالًا لكل
عملية، وزوج الذاكرة المقلوب، كلها مرفوضة. الشكل المحلي الصغير (عاملان بلا
ميزانية) مقبول لسبب محسوب: `(2 + 2) × 64 = 256` اتصالًا تبقى داخل
`max_connections` التي تحجزها الخطة، بينما `(9 + 2) × 64 = 704` تتجاوزها،
ويُثبت `test_the_unsized_local_shape_is_bounded_by_the_same_pool_the_plan_reserves`
هذا الحساب. الاختبار `test_the_validator_passes_the_rendered_production_fragment`
يثبت أن الأسطر المولَّدة يمرّرها بوّابة التشغيل.

| البند | القيمة |
| --- | --- |
| الخادم | Oracle A1.Flex في جدة، 4 OCPU، 24 GB (24576 MiB) |
| العملاء المستهدفون | 40 عميلًا في المجمع الواحد (`LIWAN_TENANT_CAPACITY`)، والسقف 42 لكل مجمع |
| سياسة قاعدة البيانات | قاعدة بيانات لكل عميل (بلا تغيير) |
| التوسع لاحقًا | تكبير الخادم حتى 4 OCPU / 30-32 GB (عندها يبلغ المثيل الواحد سقفه: 9 عمال)، ثم مجمع ثانٍ على الخادم نفسه أو خادم ثانٍ (قسم 4). حجم الخادم الإنتاجي الحالي قرار المالك |

## 1. الأرقام الناتجة

```
workers = 3
max_cron_threads = 2
db_maxconn = 8
db_maxconn_gevent = 8
limit_memory_soft = 671088640
limit_memory_hard = 838860800
```

| المكوّن | القيمة | من أين |
| --- | --- | --- |
| `workers` | 3 | الأكبر الذي يتسع للعملاء الأربعين: صيغة Odoo `2 × OCPU + 1` تعطي 9، وذاكرة الخادم تُنزلها إلى 3 (`workers_memory_cap`)، ولا يقل العدد عن 2 أبدًا |
| `max_cron_threads` | 2 | خيطا cron يفصلان المهام المجدولة عن طلبات المستخدمين |
| `db_maxconn` | 8 | اتصالات لكل عملية Odoo؛ الافتراضي في Odoo 64 يُفرط في حجز الاتصالات |
| `db_maxconn_gevent` | 8 | حوض عملية gevent (websocket): اتصال `LISTEN imbus` دائم + 7 للعمل. Odoo يعود إلى `db_maxconn` إن لم يُضبط |
| `limit_memory_soft` | 640 MiB | عامل يتجاوزه يُعاد تدويره بعد طلبه؛ وهو ما تحجزه الخطة لكل عملية |
| `limit_memory_hard` | 800 MiB | سقف العملية؛ حد الحاوية يتسع لهذا السقف لكل العمليات |
| اتصالات عملاء Odoo | 48 | `(3 + 2) × 8 + 8` |
| `pgbouncer max_client_conn` | `80` | `48 × 1.25 + 20` مرفوعًا إلى مضاعف 10 |
| `pgbouncer max_db_connections` | `90` | سقف الذاكرة المتبقية بعد الحجوزات الثابتة (المطلوب `40 × 2 + 48` ثم يُقصّ بالذاكرة)؛ يكفي 45 عميلًا |
| `pgbouncer default_pool_size` | `2` | `90 ÷ 40` لكل قاعدة، بحد أدنى 2 |
| `pgbouncer reserve_pool_size` | `2` | `2 ÷ 4` بحد أدنى 2 |
| `pgbouncer pool_mode` | `transaction` | الوضع الذي يسمح بعملاء أكثر من backends، لقواعد العملاء |
| `pgbouncer` قاعدة `postgres` | `session`، حوض 3 | `LISTEN imbus` و`cron_trigger` تحتاج جلسة دائمة: اتصال gevent + خيطا cron |
| اتصالات خدمة AI | 160 | `32 حوضًا × 5` في عملية واحدة (`MAX_STATE_CONNECTIONS`)، مباشرة إلى PostgreSQL |
| PostgreSQL `max_connections` | `401` | `90 + 3 جلسات + 160 AI + 20 محجوزة + 128 هامش` |
| PostgreSQL `shared_buffers` | 6GB | ربع ذاكرة الخادم تقريبًا (العُرف المتّبع) |
| فاصل الذاكرة المتبقي | 1024 MiB | احتياط إلزامي للخادم بعد كل البنود |
| `NUXT_SESSION_CHECK_CONCURRENCY` | `max(1, workers // 2)` = 1 | يضبطه `deploy/stack/render.py` في `sizing.env`؛ نصف العمال حتى لا تحجز كوكيز مزوّرة كل العمال |

الترتيب هنا **العملاء أولًا** (القرار الموصى به، ولم يطلب المالك غيره): الخطة تختار أكبر عدد عمال
يبقى معه حوض الاتصالات كافيًا لـ40 عميلًا. ولا يُضبط شيء لإبقاء عدد معيّن من العمال: الرقم أعلاه هو ما يعطيه `compute()`.

## 2. حساب الذاكرة: حدّ وحجز لكل حاوية

لكل حاوية رقمان. **الحد** (`mem_limit`) أقصى ما تستعمله. **الحجز** هو ما يحسبه فحص الملاءمة (أي مجموع الحجوزات + احتياط 1024 MiB ≤ ذاكرة الخادم):

- PostgreSQL وقاعدة المنصة (`control-db`): الحجز يساوي الحد كله، و`oom_score_adj: -900`، و`mem_reservation` يساوي الحد. حد PostgreSQL
  يُحسب **مرة واحدة** داخل `compute()` (المخازن المشتركة + كل الـbackends، مقرّبًا إلى GiB كاملة) ويُستعمل كما هو في سطر الخطة وفي
  اختيار عدد العمال وفي القيمة المكتوبة في compose؛ لا سطر منفصل للتنظيف التلقائي (autovacuum)، لأن عماله يحجزون `maintenance_work_mem`
  تدريجيًا حتى قيمة الإعداد فقط، وقواعد العملاء بهذا الحجم نادرًا ما تبلغها، والحد المقرَّب هو السقف؛ **ما يبلغه فعلًا غير مقاس** ويقيسه تمرين السعة H12.
- Odoo: كل عملية تُحجز عند الحد الناعم (640 MiB)، والحد يسمح بالوصول إلى الحد الصلب (800 MiB)
  لكل العمليات، و`oom_score_adj: 500`. الفرق بينهما هو **اندفاع Odoo**: 960 MiB على هذا الخادم.
- كل حاوية طويلة أخرى: الحجز يساوي الحد. حدود المنصة والحافة والحارس وAI وpgbouncer وبروكسيات الخروج
  **افتراضات غير مقاسة** (جدول قسم 4) حتى يقيسها التمرين H12.
- **تشغيل لمرة واحدة لـOdoo أو AI** (`compose run --rm odoo ...` من تأثيرات دورة حياة العميل ومن الإصدار، و`run ai` لتهيئة AI):
  تحجز الخطة **خانة واحدة** فقط، بحجم الأكبر بين عملية Odoo عند حدها الصلب (800 MiB) وخدمة AI. **الحقيقة:** عدة تشغيلات تعمل معًا اليوم
  ولا شيء يُسلسلها. حلقة وظائف العامل المشترك تسلسلية (`apps/control-plane/src/shared/job-loop.ts:11-13`)، لكن حاويات Odoo لمرة واحدة تبدأ
  أيضًا من جمع الاستخدام الخلفي لكل عميل (`commercial/scheduler.ts:194-198` و`tools/shared_saas_lifecycle/subscription_effect.py:887,907`)،
  ومن تأثير كلمة سر الدعوة (`shared-worker-main.ts:73-81`، وقفله لكل عميل فقط في `shared/internal-effect-server.ts:61-62`)، ومن حلقة التخزين
  (`shared-worker-main.ts:102-103`)، ومقبس التأثيرات يقبل ثمانية اتصالات (`deploy/control-plane/liwan-effect.socket:15-16`).
  كل تشغيل إضافي يستعمل ذاكرة **خارج الحجز**، وهو من فئة Odoo أي أول ما تقتله النواة مع الخدمة الحية: درجته `oom_score_adj` 500 مثل العمال
  الحية، فقد يصيب القتل عاملًا حيًا أيضًا. خدمة `ai` بلا `oom_score_adj` (درجتها 0)، فعبارة «ترث درجة الخدمة» صحيحة لـOdoo فقط.
  وحجم الخانة **افتراض**: تشغيل لمرة واحدة يقرأ `workers = 3` ويبدأ أبًا (prefork) لا يستدعي `set_limit_memory_hard`
  (`odoo/service/server.py:1626-1630`؛ الحد يُضبط عند `:639` وفي العمال فقط)، فسقفه الفعلي حد الحاوية لا 800 MiB. قفل مضيف لتشغيلات Odoo لمرة واحدة
  في بوابة التأثيرات متابعة مسجّلة منفصلة. مهام `control-migrate` و`control-admin` تُحجز مرة واحدة بأكبرها (512 MiB).
- **خدمتا الاستعادة** `restore-db` و`restore-odoo`: تبدأهما تأثيرات الاستعادة بالعلم `--profile restore`، وهما `restart: unless-stopped`
  ولا شيء في الشيفرة يوقفهما بعد ذلك (يزيلهما `down` اليدوي في دليل التشغيل فقط). لذلك تعملان بعد الاستعادة **خارج الحجز** حتى يوقفهما مشغّل؛
  هذه الفجوة متابعة مسجّلة خارج هذه الحزمة. تحجزهما الخطة فقط حين يسمّيهما `LIWAN_SIZING_SERVICES` في ملف البيئة المشترك، ولهما في compose دائمًا
  حد من الخطة و`oom_score_adj: 800` (أعلى من Odoo)، فإذا عملتا خارج الخطة كانتا أول ما يُقتل، قبل Odoo الحي وقبل PostgreSQL.
  **لا يمكن حجزهما على الخادم الإنتاجي الحالي (4/24):** الخطة ترفض (23072 + 1536 > 24576 بلا swap)، فكل استعادة تعمل **خارج الخطة** ما دامت جارية،
  وحاويات الاستعادة أول ما يُقتل (800)، أي أن الاستعادة نفسها قد تُقتل تحت الضغط، وهذا يمس RTO. على 4/32 تتسع الخانة مع 9 عمال. هذا جزء من قرار المالك بحجم الخادم.
- **لوحة Openship على الخادم التجريبي** حمل مضيف **غير مقاس وخارج الخطة**: لا بند لها في `staging_12g` ولا رقم مخترع لها.

ترتيب القتل عند نفاد ذاكرة الخادم: النواة تقتل أعلى `oom_score_adj` أولًا: خدمتا الاستعادة (800)، ثم عامل Odoo (500، يُعاد تشغيله)، ولا تقتل PostgreSQL (-900).
الاختبار `test_the_compose_files_carry_the_kill_order_the_plan_states` يقرأ القيم من ملفي compose، والثابت `database_outlives_odoo`
في `compute()` يفرض `قاعدة البيانات < 0 < Odoo < الاستعادة`. التحقق من القيمة التي طبّقتها النواة فعلًا يدويًا في صف دليل التشغيل A3.5:
`cat /proc/$(docker inspect -f '{{.State.Pid}}' <container>)/oom_score_adj` (`docker inspect` يعيد القيمة المطلوبة لا المطبَّقة؛ وDocker بلا صلاحيات الجذر لا يضبط قيمة سالبة).

كل بند يُحجز بأقصى حالته، لا بمتوسطه، حتى لا يتحول خطأ قياس إلى قتل عملية بنفاد الذاكرة.

| البند | MiB |
| --- | --- |
| operating system, Docker and page cache | 2048 |
| PostgreSQL shared buffers | 6144 |
| PostgreSQL 401 backends | 4010 |
| PostgreSQL rounding up to a whole GiB (the container limit) | 86 |
| Odoo 3 HTTP workers at the soft limit | 1920 |
| Odoo 2 cron threads at the soft limit | 1280 |
| Odoo 1 gevent (websocket) process at the soft limit | 640 |
| proxy (plan limit) | 256 |
| guard (plan limit) | 256 |
| web (plan limit) | 1024 |
| pgbouncer (plan limit) | 128 |
| odoo-egress (plan limit) | 128 |
| ai (plan limit) | 512 |
| ai-egress (plan limit) | 128 |
| Odoo or AI one-off run slot (one reserved; more can run at once) | 800 |
| control-db (compose limit) | 1536 |
| control-api (compose limit) | 768 |
| vendor-console (compose limit) | 512 |
| odoo-mail (compose limit) | 384 |
| one-shot job slot (control-migrate or control-admin, one at a time) | 512 |
| **المجموع المحجوز** | **23072** |
| **المتبقي من 24576** | **1504** |

المتبقي (1504 MiB) أكبر من الاحتياط الإلزامي (1024 MiB)، لذلك يمرّ التخطيط. الاختبار
`test_total_reservation_fits_the_box_with_headroom` يفرض هذا الشرط، و`test_the_reservations_written_to_compose_fit_the_ram_of_every_customer_facing_plan`
يجمع الحجوزات المكتوبة فعلًا في compose لكل خطة موجّهة للعملاء ويقارنها بالذاكرة، و`test_a_memory_tight_box_shrinks_workers_instead_of_overcommitting`
يثبت أن خادمًا أصغر يُنقص عدد العمال بدل تجاوز الذاكرة.

**ما لا يُحجز، وسببه:**

- `control-migrate` و`control-admin`: مهام لمرة واحدة، تُحجز مرة بأكبرها (سطر الخانة في الجدول).
- `control-worker`: متوقف في الوضع المشترك (يعمل في الوضع المخصص فقط)، وله حد في compose بلا حجز.
- `tiktok-relay` و`tenant-storage` و`tenant-storage-egress`: يُحجزان فقط حين يسمّيها المفتاح `LIWAN_SIZING_SERVICES` (`tiktok` أو `tenant-storage`)
  في ملف البيئة المشترك، فلا شيء آخر يقول ما يعمل: `tenant-storage` يُفعَّل بـ`LIWAN_TENANT_STORAGE_ENABLED=true` في ملف بيئة العامل ويبدؤه تأثيره بلا
  علم ملف تعريف، و`tiktok-relay` يُبدأ يدويًا بـ`--profile tiktok`. **على مضيف إنتاج فُعِّل فيه تخزين العميل أضِف `tenant-storage` إلى المفتاح** (صف A4.15)،
  وإلا يعمل `tenant-storage-egress` (128 MiB) ومهمة المزوّد (256 MiB لكل تشغيل) خارج الحجز. لها حدود من الخطة و`oom_score_adj: 800` دائمًا؛
  الاسم المجهول في المفتاح يُرفض بالاسم، ويقبل `python3 -B deploy/odoo_sizing.py --sizing-services ...` المفتاح نفسه.
- `restore-db` و`restore-odoo`: كما فوق.

يُبنى الحجز وجدول الذاكرة وحدود compose من جدول واحد (`PLAN_SERVICES` في `deploy/odoo_sizing.py`)، والاختبار
`test_every_service_of_both_compose_files_is_classified_and_no_name_is_stale` يقارن أسماءه بخدمات الملفين ويفشل عند أي تباعد.
**لا شيء يربط `LIWAN_BOX_PROFILE` بذاكرة المضيف الفعلية:** من يضبط ملفًا أكبر من ذاكرة خادمه تُنتج له الخطة أرقامًا لا يتسع لها.

## 3. سلسلة الاتصالات

السلسلة تُفحص كسلسلة واحدة، لا كأرقام منفصلة:

```
(3 workers + 2 cron) × 8 + 8 gevent  =  48  اتصال عميل Odoo
48 × 1.25 + 20                       = 80  pgbouncer max_client_conn   (48 ≤ 80)
حوض pgbouncer بعد الحجوزات            =  90  pgbouncer max_db_connections
90 + 3 جلسات + 160 AI + 20 + 128      = 401  PostgreSQL max_connections
```

القواعد المفروضة في `compute()`:

- `connections_fit_pgbouncer`: اتصالات Odoo لا تتجاوز حد عملاء pgbouncer، وإلا
  توقف العمال عند أول ذروة.
- `pgbouncer_fits_postgres`: اتصالات pgbouncer الخلفية + المحجوزة + الهامش تساوي
  `max_connections` بالضبط، فلا يُحجز رقم لا يُستخدم ولا يُتجاهل رقم.
- `memory_fits_box`: مجموع الحجوزات + الاحتياط ≤ ذاكرة الخادم، إلا خادمًا غير موجّه للعملاء (قسم 5).
- `databases_fit_in_ram` و`only_non_customer_facing_overcommits` و`database_outlives_odoo`.
- `workers_within_cpu_formula` و`workers_at_least_two`: العمال لا يتجاوزون صيغة Odoo ولا يقلّون عن اثنين.

عملية gevent (websocket) تبدأها Odoo 19 في وضع prefork إلى جانب العمال وcron
(`odoo/service/server.py:944-948`). فرضية مسمّاة: بلا `limit_memory_hard_gevent` يعود
سقف ذاكرتها إلى `limit_memory_hard`، فتدخل في حد حاوية Odoo بـ800 MiB وتُحجز عند الحد الناعم.
حوضها `db_maxconn_gevent` يُضبط صراحة (وإلا استعملت `db_maxconn`، `odoo/sql_db.py:823`)،
وفيه اتصال `LISTEN imbus` الدائم (`addons/bus/models/bus.py:240`).

خدمة AI تتصل بـPostgreSQL مباشرة لا عبر pgbouncer، وأسوأ حالة لعملية واحدة
`MAX_STATE_CONNECTIONS = 160` في `apps/ai-service`؛ القيمة منسوخة في
`AI_STATE_CONNECTIONS_PER_PROCESS` ويقرأ الاختبار ملف الخدمة فيفشل عند أي تباعد.
مهمة التنظيف المجدولة (`liwan_ai_service.cleanup`) تبني أحواضها الخاصة أيضًا لكنها
خارج الافتراض (`AI_STATE_PROCESSES = 1`): قرار المالك (2026-12-07)، وتستعير هامش الاتصالات وقت تشغيلها.

الهامش (128) هو ضعف حمولة عملية Odoo الافتراضية (64)، فيتحمل إعادة تشغيل عملية
أو خادم تطبيق ثانٍ دون رفض اتصال. الاختبار
`test_raising_db_maxconn_past_the_budget_is_refused` يثبت أن رفع `db_maxconn`
إلى 64 (افتراضي Odoo) يُرفض بدل أن يُنتج خطة تُسقط الاتصالات.

## 4. التوسع بتكبير الخادم، والفرضيات

الجدول التالي ناتج `compute()` نفسه لكل صندوق (يعيد الاختبار `test_the_scale_up_table_is_what_the_plan_computes` توليده ويقارنه).
**هذه أرقام خطة من الحدود، لا قياسات.** التمرين H12 يقيس ذاكرة سجل كل عميل فعليًا.

| الصندوق (OCPU / GB) | العمال | العملاء | حوض pgbouncer | حد PostgreSQL | حد / حجز Odoo | المحجوز / الذاكرة (MiB) | تجاوز الحجز (MiB) | سقوف مطبَّقة |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 4 / 24 | 3 | 40 | 90 | 10240m | 5120m / 3840m | 23072 / 24576 | 0 | workers_memory_cap pool_memory_cap |
| staging 2 / 12 | 2 | 10 | 20 | 5120m | 4096m / 2560m | 15360 / 12288 | 4096 | pool_memory_cap |
| 4 / 28 | 8 | 40 | 90 | 11264m | 9216m / 7040m | 27296 / 28672 | 0 | workers_memory_cap pool_memory_cap |
| 4 / 30 | 9 | 40 | 140 | 12288m | 10240m / 7680m | 28960 / 30720 | 0 | pool_memory_cap |
| 4 / 32 | 9 | 40 | 180 | 13312m | 10240m / 7680m | 29984 / 32768 | 0 | - |
| 8 / 48 | 9 | 40 | 180 | 17408m | 10240m / 7680m | 34080 / 49152 | 0 | workers_gate_cap |
| 16 / 96 | 9 | 40 | 180 | 29696m | 10240m / 7680m | 46368 / 98304 | 0 | workers_gate_cap |

- عدد العمال في المثيل الواحد لا يتجاوز 9 (`workers_gate_cap`): بوّابة الاتصالات `MAX_ODOO_CLIENT_CONNECTIONS = 96`
  هي رقم خطة قديمة مجمّدًا، لا حدّ من PostgreSQL أو pgbouncer. **المثيل الواحد يبلغ سقفه (9 عمال، 40 عميلًا) عند 30 GB** (مع `pool_memory_cap`) **ولا سقف عند 31 GB**؛
  ويُثبت الاختبار `test_the_documented_threshold_for_nine_workers_is_pinned` 29 → 8 و30 → 9. الملف `a1_4ocpu_32g` في `BOX_PROFILES` هو الحجم 4/32 بهامش. **حجم الخادم الإنتاجي الحالي (4/24) قرار المالك.**
- بعد ذلك: مجمع Odoo ثانٍ على الخادم نفسه (حزمة منفصلة) أو خادم ثانٍ؛ تكبير الخادم وحده لا يزيد السعة.
- الخادم التجريبي (staging) غير موجّه للعملاء ومُفرط الحجز عمدًا (قسم 5).
- لا شيء يمنع اليوم تسجيل عملاء فوق السعة: لا يوجد فحص سعة عند التسجيل. السطر `plan_serves_fewer_tenants` في `render.py`
  يرفض فقط خطة لا تخدم عدد العملاء المعلن في `LIWAN_TENANT_CAPACITY`.

| الفرضية | القيمة | ما يغيّرها |
| --- | --- | --- |
| عدد العملاء | 40 | سعة المجمع الواحد (`LIWAN_TENANT_CAPACITY`)؛ السقف 42 لكل مجمع، ويُشتق من `LIMIT_MEMORY_SOFT_MIB // 15` (قاعدة ذاكرة سجلات Odoo، `odoo/service/server.py:1556-1562`) |
| ذروة العامل | 640 MiB حجز، 800 MiB حد | قياس فعلي بعد أول 10 عملاء (H12) |
| مساحة PostgreSQL للـbackend | 10 MiB | قياس فعلي عند الحمل |
| `shared_buffers` | 6 GiB | تغيير حجم الخادم |
| الاحتياط للخادم | 2048 MiB | تغيير صورة النظام |

حدود الحاويات التالية **افتراضات غير مقاسة**، قيم بدء يصححها التمرين H12:

| الحاوية | MiB |
| --- | --- |
| proxy | 256 |
| guard | 256 |
| web | 1024 |
| pgbouncer | 128 |
| odoo-egress | 128 |
| ai | 512 |
| ai-egress | 128 |
| tiktok-relay | 256 |
| tenant-storage | 256 |
| tenant-storage-egress | 128 |
| restore-db | 512 |
| restore-odoo | 1024 |

**ذاكرة سجل كل عميل ما زالت غير مقاسة.** تمرين السعة المخطَّط (H12) هو الذي يقيسها؛ إلى أن يُجرى لا تتجاوز هذه الصفحة
حدود الحاويات المكتوبة أعلاه، ولا تدّعي رقمًا لذاكرة العميل الواحد. رفع الحد 40 أو البوّابة 96 أو الحد الناعم 640 يحتاج هذا القياس.

كل فرضية ثابت مسمّى في `Assumptions`؛ تغييرها يعني إعادة الحساب لا تعديل الأرقام
يدويًا. الصفحة والشيفرة والاختبار تُحدَّث في الالتزام نفسه.

## 5. الخادم التجريبي: مُفرط الحجز عمدًا

`staging_12g` (2 CPU، 12 GB، 4 GB swap، ويستضيف لوحة Openship) غير موجّه للعملاء. ملفه `customer_facing=False` و`swap_gib=4`،
وعمال Odoo ثابتون عند 2 وcron واحد، و10 عملاء. المحجوز 15360 MiB من 12288، أي تجاوز 4096 MiB
**يساوي الـswap (4096) بلا أي هامش**. لا يحجز هذا الملف خانة التشغيل لمرة واحدة ولا خدمتي الاستعادة: كلاهما تجاوز إضافي هناك.
بلا هامش، أي خدمة اختيارية في `LIWAN_SIZING_SERVICES` أو خانة تشغيل حجزتها الخطة تجعل `memory_fits_box` يفشل فيتوقف التوليد والإصدار (الرسالة
تسمّي السبب: التجاوز مقابل الـswap والمفتاح). وعلى المضيف فعلًا: تشغيل Odoo لمرة واحدة (800 MiB) يأكل من احتياط 1024 MiB فيتسع فيه،
أما الاستعادة (1536 MiB) فلا تتسع فيه. القواعد المفروضة بالاختبار: قواعد البيانات ونظام التشغيل والاحتياط تتسع في الذاكرة وحدها، والتجاوز لا يزيد عن الـswap،
ولا يتجاوز الحجز إلا خادم غير موجّه للعملاء. لوحة Openship وحافتها حمل غير مقاس خارج الخطة (قسم 2). يُحدَّد الملف في
`deploy/environments/staging.env.example` بسطرين: `LIWAN_BOX_PROFILE=staging_12g` و`LIWAN_TENANT_CAPACITY=10`.
**خطوة مضيف:** الملف الحي على خادم staging يحتاج السطرين نفسيهما عند النشر التالي إلى staging؛ لا يغيّر هذا الالتزام شيئًا على الخادم.

## 6. أهداف الاستمرارية

| الهدف | القيمة | الحالة |
| --- | --- | --- |
| RPO (أقصى فقد بيانات) | ساعة واحدة | نسخ كل ساعة محفوظة 7 أيام، ويومية محفوظة 30 يومًا |
| RTO (أقصى زمن استعادة) | 4 ساعات | الاستعادة تُنفَّذ بطلب من الدعم، لا بواجهة العميل |
| موقع النسخ | الرياض | مشفّرة قبل مغادرة خادم جدة |

الأرقام تُقاس بتمرين `deploy/rpo_rto_drill.py` وسجل تمرين الاستعادة
`python3 -B -m deploy.backup drill`؛ لا تُعلن قبل نجاح تمرين حقيقي.

## 7. pgpouncer: ما لم يُثبَت بعد

قاعدة `postgres` (تُستعمل لـ`LISTEN imbus` و`cron_trigger`) تُخدَم بوضع `session` في
الملف المُركَّب `pgbouncer.ini`، وقواعد العملاء تبقى `transaction`.

الوضع `transaction` مُجرَّب في اختبار دخان على قاعدة scratch
(`deploy/loadtest/results/COMPARISON.md`): قراءات وكتابات وcron تعمل. ما لم يُثبت
بعد هو التوافق العميق — advisory locks بين العمال و`NOTIFY` للمحادثات الحية — تحت
حمل ممتد (soak) على بيئة تمثيلية. حتى يُثبت ذلك، يبقى pgbouncer اختياريًا في
الإنتاج: إن أُغلق، تعمل Odoo مباشرة مع PostgreSQL على نفس الأرقام باستثناء أن
`db_maxconn` يصبح هو حد الاتصالات الفعلي.

# PharmaOS — تقرير تدقيق الجاهزية للإنتاج

**تاريخ المراجعة:** 22 ديسمبر 2026  
**المستودع:** https://github.com/mi9092921-alt/pharmaos  
**الفرع:** `feat/design`  
**Commit محل المراجعة:** `53af01331c932adb4ce230ce6d8a70fa3fac0aa7`  
**CI Run:** https://github.com/mi9092921-alt/pharmaos/actions/runs/51061598219  
**نوع العمل:** مراجعة فقط — لم تُعدّل ملفات المستودع أو قاعدة البيانات أو إعدادات CI.

---

## 1. القرار التنفيذي

# NOT READY FOR PRODUCTION

المشروع متقدم هندسيًا، ونجاح CI الحالي حقيقي ومطابق للـCommit الذي فُحص. كما توجد حماية قوية في أجزاء حساسة من البيع والمخزون والمصادقة والـRBAC والنسخ الاحتياطي.

لكن لا أوصي بإطلاق تجاري عام على الحالة الحالية للأسباب المثبتة التالية:

1. **High — كشف بيانات الهوية والتأمين للموظفين الذين لديهم صلاحية عرض العميل فقط.**
2. **High — استلام أمر الشراء قد يُسجّل نفس التوريد مرتين من شاشة الويب عند إعادة إرسال طلب لم يصل رده، ما يضخم المخزون.**
3. **High عند اشتراط التكامل — ETA وEDA الحقيقيان غير منفذين؛ الموجود محاكيات محلية وHTTP adapters من نوع Stub.**
4. **Release gate غير مكتمل — لا يثبت CI الحالي بناء مثبّت Windows من الـCommit الحالي أو توقيعه وتشغيله على جهاز Windows نظيف.**
5. **Mobile gate غير مكتمل — تطبيق Android موجود، لكن وثيقة المشروع تصرح بأنه لم يُشغّل على جهاز Android حقيقي، وهو مستبعد من pnpm workspace.**
6. **التعافي على جهاز مختلف، والطباعة والماسح ودرج النقد في بيئة صيدلية مستهدفة، لم يكتمل إثباتها للإصدار الحالي.**
7. **كتالوج الأدوية المصري وحزمة DDI السريرية الفعلية ليسا ضمن الملفات التي أمكن التحقق منها في المستودع؛ يحتاجان artifact خارجيًا موثقًا وقبولًا تشغيليًا/سريريًا.**

يمكن استخدام المشروع في بيئة QA أو Pilot منضبطة بعد معالجة خطر الاستلام وخصوصية PII، وبشرط تعطيل/عدم تسويق أي تكامل لم يكتمل. هذا لا يساوي الجاهزية للإطلاق التجاري.

## 2. منهجية وحدود الأدلة

- تم فحص GitHub للفرع والـCommit والـtree والملفات الأساسية والـmigrations وسجلات الـCI وملفات الاختبارات والنتائج التجريبية.
- شجرة المستودع في الـCommit المحدد تضم **1,267 entry** ولم تكن مقتطعة.
- تم تتبع مسارات تنفيذ مختارة من الواجهة إلى الخدمة وقاعدة البيانات، خصوصًا البيع، استلام المشتريات، العملاء، الصلاحيات، النسخ الاحتياطي، DDI والتكاملات.
- لم يتم إجراء هجوم على خدمة إنتاج، أو إرسال بيانات ضريبية/دوائية حقيقية، أو تشغيل ترحيل على قاعدة إنتاج.
- لم أتمكن من إعادة استنساخ المستودع وتشغيل الفحوص محليًا في بيئة هذه الجلسة بسبب تعذر الوصول الشبكي إلى GitHub من بيئة التنفيذ. لذلك أرقام الاختبارات أدناه هي نتائج CI المسجلة، وليست ادعاءً بأنني أعدت تشغيلها محليًا.
- لا أملك artifact حزمة DDI الإنتاجية الخارجية أو جهاز Windows/Android/طابعة فعلية ضمن بيئة الفحص؛ أي حكم يعتمد عليها مصنف على أنه غير متحقق.

**قواعد التصنيف:**
- Confirmed Bug: خطأ تنفيذي مدعوم بمسار كود واضح.
- Confirmed Security Vulnerability: تعرض أمني مثبت.
- Functional Gap: تكامل أو وظيفة غير مكتملة.
- Design/Operational Weakness: ضعف أو شرط تشغيل يحتاج قبولًا.
- Unverified: لا تتوفر أدلة كافية للحكم.

---

## 3. Phase 0 — Repository Baseline

| البند | النتيجة |
|---|---|
| Repository | `mi9092921-alt/pharmaos` |
| Branch | `feat/design` |
| Current HEAD | `53af01331c932adb4ce230ce6d8a70fa3fac0aa7` |
| CI Run | `51061598219` — completed / success |
| CI head SHA | `53af01331c932adb4ce230ce6d8a70fa3fac0aa7` |
| تطابق HEAD مع CI | نعم، الـRun اختبر نفس Commit الموجود على الفرع وقت الفحص |
| علاقة الفرع بـmain | ahead by 23 commits / behind by 0 عند الفحص |
| PR base | `main` عند SHA `dca011f71b57c58887a5dca720cfbda63866ff44` |

**النتيجة:** لا توجد فجوة Commit بين الفرع والـCI Run المشار إليه. هذا يزيل احتمال الاعتماد على CI قديم بالنسبة إلى الـHEAD الذي فُحص، لكنه لا يثبت أن كل مكونات المنتج أو الأجهزة أو التكاملات قد اختُبرت.

روابط baseline:
- https://github.com/mi9092921-alt/pharmaos/tree/feat/design
- https://github.com/mi9092921-alt/pharmaos/commit/53af01331c932adb4ce230ce6d8a70fa3fac0aa7
- https://github.com/mi9092921-alt/pharmaos/actions/runs/51061598219

### تقنيات المشروع كما ظهرت في الملفات

- Backend: FastAPI / Python 3.12 / SQLAlchemy async / PostgreSQL 17.
- Web: Next.js 16 / React 19 / TypeScript / Tailwind 4 / TanStack Query.
- Desktop: Electron 44 يغلّف واجهة Next.js محلية.
- Mobile: Expo 58 / React Native 0.88 / وحدة Native Android خاصة بالمشروع.
- Database: migrations ضمن `supabase/migrations` وتُدار عبر `packages/db/scripts`؛ التشغيل المحلي موصوف بأنه قاعدة محلية Offline-first.
- Infrastructure: Docker Compose لخدمتي PostgreSQL وRedis، مع ربطهما إلى `127.0.0.1`.
- Security: JWT RS256، CSRF، صلاحيات مركزية، عزل فرعي، وOS keystore في وضع الإنتاج.

وثائق المشروع تحدد المنتج الحالي بأنه فرع محلي واحد وOffline-first، وتذكر أن Cloud Sync وMulti-branch مؤجلان بقرار مالك المشروع. لذلك لا أصنف غياب المزامنة السحابية متعددة الفروع كعيب في النطاق الحالي.

## 4. نتائج CI الفعلية

الـWorkflow `.github/workflows/ci.yml` يحتوي ثلاثة Jobs:

| Job | ما نُفّذ | النتيجة المسجلة |
|---|---|---|
| JS | pnpm install frozen lockfile، format check، lint، typecheck، build، guards، tests | نجاح |
| Python | Ruff، Black، mypy، migrations/seeds، pytest على PostgreSQL 17، license CLI tests | نجاح |
| Migrations | RBAC seed freshness، up/down/re-up، إعادة تطبيق migrations مرتين | نجاح |

سجلات الاختبارات:
- API Python: **1,391 passed, 1 warning**.
- License CLI: **13 passed**.
- JavaScript checks/build/tests: نجاح حسب خطوات الـJob.
- Database migration up/down/re-up وidempotent double-apply: نجاح.
- RBAC seed freshness: نجاح.

تحذيرات الرن:
- تحذير Starlette deprecation متعلق باستخدام `httpx` مع `TestClient`.
- 28 تحذير ESLint من `console`.
- تحذيرات Node deprecation (`DEP0169` و`DEP0040`).
- ثلاثة تحذيرات CSS optimization.

هذه التحذيرات لا تُبطل نجاح الـCI، لكن يجب التعامل معها في صيانة المشروع.

### ما لم يختبره هذا الـCI

- لا يوجد Windows runner لبناء/اختبار المثبّت النهائي.
- لا يتم تنزيل أو تشغيل Electron binary؛ المتغير `ELECTRON_SKIP_BINARY_DOWNLOAD=1` يجعل خطوة Desktop في الأساس TypeScript build/typecheck.
- لا يوجد Android Gradle build أو جهاز Android في الـworkflow.
- لا يوجد Browser E2E شامل لمسار البيع والاستلام على متصفح حقيقي.
- لا يوجد اختبار طابعة/ماسح/درج نقد على جهاز فعلي.
- لا توجد خطوة dependency vulnerability audit واضحة مثل `pnpm audit` أو `pip-audit` ضمن الـworkflow.

## 5. Findings

### F-SEC-001 — بيانات الهوية والتأمين تظهر لمن يملك customers.view فقط

**Severity:** High  
**Confidence:** High  
**Status:** Confirmed Security Vulnerability  
**Reproduction:** مسار التنفيذ مؤكد من الكود واختبار API؛ لم يُختبر على إنتاج.

**الأدلة:**
- `packages/shared/src/permissions.ts:90` — `customers.view` مُمنوحة عبر `ALL_ROLES`.
- `apps/api/src/pharmaos_api/routers/customers.py:124–132` — `GET /api/v1/customers/{customer_id}` يعتمد صلاحية عرض العميل فقط ثم يعيد `svc.detail`.
- `apps/api/src/pharmaos_api/services/customer_service.py:86–94` — `detail()` يفك تشفير `national_id` و`insurance_number` ويضمّنهما في الاستجابة.
- `apps/api/tests/test_customers_m5.py:362–383` — اختبار الصلاحيات يثبت أن الكاشير يستطيع قراءة تفاصيل العميل (HTTP 200).
- `apps/api/src/pharmaos_api/branch_access.py:85–89` واختبارات `test_customer_branch_scope.py` تضيف حارس نطاق الفرع؛ لا يوجد دليل هنا على تجاوز الفرع، والمشكلة داخل فرع المستخدم المسموح.

**السبب الجذري:** صلاحية قراءة سجل العميل وصلاحية قراءة بيانات الهوية والتأمين مدمجتان في صلاحية واحدة. التشفير أثناء التخزين لا يحمي من فك التشفير وإرجاع البيانات لكل حامل `customers.view`.

**الأثر:** كشف PII لموظف لا يحتاجه بالضرورة لأداء مهامه اليومية، وإمكان جمع بيانات الهوية والتأمين عبر استدعاءات تفاصيل العملاء.

**الإصلاح المقترح:**
1. إضافة صلاحية مستقلة لعرض PII مثل `customers.pii.view`، مع منحها للأدوار التي تحتاجها فقط.
2. إخفاء/حجب الحقول الحساسة افتراضيًا في استجابة detail/list/export.
3. تسجيل كل كشف للبيانات الحساسة في Audit Log، وربط الكشف بسبب/سياق تشغيلي عند الحاجة.

**Acceptance Criteria:** اختبارات API لكل دور تُثبت عدم إرجاع القيم الأصلية دون صلاحية PII، مع الحفاظ على صلاحيات البحث والبيع المعتادة، واختبارات تمنع تسريبها في التصدير وسجل المشتريات.

**Regression Risks:** واجهات العميل والإيصالات والتقارير التي تتوقع PII قد تتأثر؛ يجب تحديد كل مستهلك قبل تغيير DTO.

### F-BIZ-002 — إعادة طلب استلام الشراء قد تضاعف المخزون المسجل

**Severity:** High  
**Confidence:** High  
**Status:** Confirmed Bug من الكود الحالي  
**Reproduction:** السيناريو مشتق مباشرة من المسار؛ لم أُشغّل طلبين متزامنين على قاعدة فعلية.

**الأدلة:**
- `apps/web/src/lib/api.ts:1592–1596` — `receivePurchaseOrder()` يرسل `{ receipts }` فقط ولا يرسل `idempotency_key`.
- `apps/api/src/pharmaos_api/routers/purchases.py:161–166, 299–325` — الحقل اختياري في API.
- `apps/api/src/pharmaos_api/services/purchase_service.py:430–492` — حماية replay تعتمد على وجود المفتاح؛ لا يوجد قفل ظاهر لـPO/بنود الشراء قبل فحص الكمية.
- `purchase_service.py:456–475` — التحقق يقارن الكمية المطلوبة مع `item.qty_received` المقروءة قبل المعاملة.
- `purchase_service.py:494–530` — الطلب المقبول ينشئ دفعة جديدة ويزيد `qty_received`.
- `supabase/migrations/20260711001200_purchase_orders.sql` — قيد `chk_po_item_qty` يتحقق من `qty_ordered > 0 AND qty_received >= 0` فقط، ولا يفرض `qty_received <= qty_ordered`.
- `apps/api/src/pharmaos_api/models/operations.py:14–34` و`20260711000500_skeleton_operational.sql:24–47` — لا يظهر قيد فريد يمنع إدخال دفعتين بنفس رقم الدفعة للدواء/الفرع.
- `apps/api/tests/test_purchases_po_m2.py:642–688` — يوجد اختبار تجاوز تراكمي 15+15 على أمر 20، واختبار replay **بالمفتاح نفسه**؛ لا يوجد اختبار replay دون مفتاح أو اختبار تزامن.

**سيناريو قابل للوصول:** أمر شراء لكمية 20، المستخدم يستلم 10. الخادم يحفظ الدفعة الأولى لكن الاستجابة تضيع. شاشة الويب لم ترسل idempotency key؛ يعيد الموظف إرسال نفس الطلب. القيمة الحالية 10، و10 + 10 لا تتجاوز 20، لذلك يُقبل الطلب الثاني وينشئ دفعة/حركة أخرى، ويصبح `qty_received` 20 رغم أن المورد سلّم 10 فقط.

**الأثر:** مخزون وهمي، وتضخم قيمة المخزون، وإمكان بيع كمية غير موجودة فعليًا، واختلاف دفتر الحركة والدفعات عن التسليم الحقيقي.

**الإصلاح المقترح:**
1. جعل idempotency key إلزاميًا في API والواجهة، وتوليده لكل عملية استلام وحفظه حتى حسم نتيجة الطلب.
2. قفل أمر الشراء/بنوده بـ`SELECT ... FOR UPDATE` أو تطبيق تحديث ذري مشروط يمنع تجاوز الكمية حتى عند تعدد المفاتيح.
3. إضافة حماية DB مناسبة تمنع الحالات غير الصحيحة.
4. جعل replay بنفس key ونفس payload يعيد النتيجة الأصلية، ورفض إعادة استخدام المفتاح مع payload مختلف بدل إسقاطه بصمت.

**Acceptance Criteria:** إعادة إرسال الطلب دون استجابة لا تنشئ دفعة ثانية؛ طلبان متزامنان بمفتاح واحد أو مفتاحين مختلفين لا يتجاوزان الكمية؛ مجموع حركات purchase_in يساوي الكمية المقبوضة الفعلية؛ لا تتجاوز qty_received الكمية المطلوبة.

### F-COMP-004 — ETA وEDA الفعليان غير منفذين

**Severity:** High إذا كانت التكاملات مطلوبة لنشاط الصيدلية؛ وإلا فهي ميزة غير جاهزة يجب عدم تسويقها كتكامل فعلي  
**Confidence:** High  
**Status:** Confirmed Functional Gap

**الأدلة:**
- `apps/api/src/pharmaos_api/services/compliance/eta_adapter.py:3–16, 43–75` — المحاكي المحلي هو الافتراضي؛ التوقيع SHA-256 تمثيلي وليس X.509؛ `HttpEtaAdapter.sign/submit` يرفعان خطأ pending بدل إرسال حقيقي.
- `apps/api/src/pharmaos_api/services/compliance/eda_tt_adapter.py:3–13, 32–50` — المحاكي افتراضي، و`HttpEdaTtAdapter.report` Stub.
- `README.md` يذكر أن القبول الحقيقي pending credentials.

**الأثر:** نجاح محاكي الاختبار لا يعني إرسال الإيصال أو تقرير التتبع إلى الجهة الحقيقية أو قبولهما.

**الإصلاح المطلوب:** تنفيذ HTTP clients الفعلية، OAuth/الشهادات والتوقيع الحقيقي، إعداد القنوات والاعتمادات، ثم اختبارات sandbox/قبول واقعية، والتحقق من retry/status/rejection. يجب أن تظل حالة المحاكاة واضحة في UI والتقارير.

### F-CLIN-005 — تغطية DDI السريرية غير كافية لإثبات فحص شامل

**Severity:** High إذا سُوّق DDI على أنه فحص سريري شامل؛ وإلا Medium كميزة محدودة النطاق  
**Confidence:** High  
**Status:** Partially Confirmed — ملف إصدار البيانات الخارجي غير متاح ضمن المستودع للفحص المباشر.

**الأدلة:**
- `apps/api/src/pharmaos_api/services/ddi_service.py:197–305` — الأزواج التي تدخل تحذيرات الإنتاج تتطلب `CLINICALLY_APPROVED` و`clinical_review_status == approved`.
- `apps/api/src/pharmaos_api/services/sales_service.py:1057–1064` — مسار البيع يمرر `allow_test_warnings=False`؛ أي أن علاقات الاختبار/غير المعتمدة لا تتحول لتحذيرات إنتاج معتمدة.
- `docs/ddi-review-queue-20261128-ar.md` يسجل 23,300 علاقة في قائمة المراجعة السريرية، ويمنع تعيين خطورة/أثر/إدارة علاجية آليًا قبل مراجعة الصيدلي.
- `apps/api/tests/test_ddi_service.py` يحتوي اختبارًا باسم `test_production_dataset_loads_seven_approved_pairs_and_meets_latency`؛ لكن artifact الخارجي المشار إليه غير موجود ضمن Git فلا يمكن التحقق من محتواه الحالي.
- `installer/ddi-runtime-release.json` يحدد ملفات runtime خارجية مطلوبة للإصدار.

**السبب/الأثر:** المحرك نفسه يفشل بصورة محافظة تجاه البيانات غير المعتمدة، وهذا جيد من ناحية عدم اختراع تحذيرات. لكن هذا يعني أيضًا أن قلة الأزواج المعتمدة قد تترك نطاقًا واسعًا من الأدوية دون تغطية تحذير سريري.

**المطلوب:** تحديد التغطية الدوائية الفعلية لكل release، وإظهار حالة عدم اكتمال DDI للصيدلي، ومراجعة بشرية موثقة ذات مصدر وإصدار وتاريخ. لا يجوز ترقية العلاقات pending إلى تحذيرات تلقائيًا.

### F-CAT-006 — كتالوج الأدوية المصري الإنتاجي غير قابل للتحقق من المستودع

**Severity:** Medium  
**Confidence:** High بالنسبة لمحتويات Git؛ بيانات الجهاز الفعلية Unverified  
**Status:** Functional/Release Gap جزئي

**الأدلة:**
- `tools/dev-seed/demo_catalog_inventory.csv` يحتوي 12 صنفًا تجريبيًا، وحقول GTIN فارغة.
- لا تظهر حزمة 25,000 صنف الإنتاجية ضمن الملفات المتعقبة التي فُحصت.
- `docs/pilot-checklist.md` يطلب من المشغّل توفير ملف كتالوج/استيراد الصيدلية عند التهيئة.
- `docs/catalog-trust-ar.md` يصف سير مراجعة ومصدر بيانات جيدًا، لكنه لا يثبت وجود مصدر إنتاجي حي أو جدول تحديث دوري.

**الأثر:** لا يمكن إثبات أن الصيدلية ستحصل من التثبيت وحده على أسماء وباركودات وأسعار وبدائل مصرية موثوقة ومحدثة.

**المطلوب:** إرفاق catalog release مستقل بمصدر وترخيص وإصدار وتاريخ تحديث وhash، واجتياز قواعد الازدواجية والتحقق من barcode/GTIN والصفوف المحجوزة قبل استيراده.

### F-MOB-007 — تطبيق Android غير مقبول ميدانيًا وغير مشمول في CI

**Severity:** High إذا كان تطبيق Mobile ضمن المنتج المطروح؛ وإلا Not Applicable لحين إدخاله في نطاق الإصدار  
**Confidence:** High  
**Status:** Confirmed Unverified Release Gate

**الأدلة:**
- `apps/mobile/modules/pharmaos-device/UNVERIFIED.md:3–20` يصرح بأن التطبيق لم يعمل على أي جهاز Android حقيقي، وأن keystore/TLS pinning/cleartext/reboot/rendering لم تُختبر على جهاز.
- `pnpm-workspace.yaml` لا يتضمن `apps/mobile`.
- `apps/mobile/package.json` يعرّف Expo/Jest scripts، لكن لا توجد ملفات test داخل `apps/mobile` في شجرة الـCommit.
- لا يوجد Android build في CI.
- `UNVERIFIED.md:30–35` يذكر أن `Verify-Firewall.ps1` غير مكتوب حتى تاريخ الملف.

**المطلوب:** إدخال typecheck/Jest/Gradle build في CI، ثم تنفيذ V1–V10 على هاتف Android فعلي، وتوثيق TLS pinning، hardware keystore، reboot، revoke/wipe، offline/stale behavior، وتوقيع APK/AAB.

### F-REL-008 — بناء Windows والتوقيع وقبول الجهاز غير مثبتة للـCommit الحالي

**Severity:** High كمانع إصدار تجاري للنسخة الحالية؛ Medium كتجهيز قبل Pilot محدود  
**Confidence:** High  
**Status:** Partially Confirmed / Unverified Artifact

**الأدلة:**
- `.github/workflows/ci.yml:29–52` يشغّل JS على Ubuntu، و`ELECTRON_SKIP_BINARY_DOWNLOAD=1` يوضح أن Electron binary لا يُنزّل ولا يُشغّل.
- `apps/desktop/package.json` يعرّف `dist` على أنه `pnpm build && electron-builder --win nsis`، وهذه الخطوة ليست ضمن CI الحالي.
- `installer/README.md` يذكر أن المثبّت غير موقّع رقميًا وأن اختبارات Windows النظيفة/الترقية/الاستعادة/الإغلاق غير مكتملة.
- `docs/hardware-pass-checklist-ar.md:54–65` يسجل إفادة قبول ميداني عام بتاريخ 2026-11-28 على artifact `PharmaOS-Setup-1.1.0.exe`، لكنه يصرح أن طرازات الماسح والطابعة ودرج النقد غير محددة، كما أن ذلك artifact أقدم من Commit 22 ديسمبر 2026.
- `docs/pilot-checklist.md` لا تزال بنود قبول الجهاز والطباعة والماسح وانقطاع الكهرباء ضمن قائمة غير مكتملة.

**المطلوب:** بناء المثبّت من SHA الحالي، التحقق من SHA256 للملف الناتج، التوقيع الرقمي، اختبار Windows نظيف وترقية من إصدار سابق، فشل/استئناف التثبيت، restore، auto-start، printer/scanner/cash drawer، وتوثيق الأجهزة المعتمدة.

### F-DR-009 — الاستعادة عبر جهاز Windows ثانٍ لم تُثبت فعليًا

**Severity:** High من منظور استمرارية الأعمال؛ Medium إذا بقيت البيئة Pilot مع نسخ خارجية مجربة  
**Confidence:** High  
**Status:** Partially Confirmed

**الأدلة الإيجابية:**
- `docs/wave1-backup-dr-ar.md` يوثق AES-256-GCM، نسخة يومية، checksum SHA-256، وجهة ثانوية اختيارية، retention، backup health، ونسخة إلزامية قبل الترقية.
- `apps/api/tests/test_wave1_backup_dr.py` يستعيد النسخة إلى قاعدة بيانات اختبار مختلفة ويقارن counts والـpermissions.
- `tools/release-prep/results/crash_results_20261027T030300.json` يحتوي 50 دورة power/client crash، ولم تظهر عدم اتساق في invariants الخمسة المسجلة.

**الحد المتبقي:** الوثيقة نفسها تقول إن restore على جهاز آخر حقيقي يحتاج جهاز Windows نظيف ومفتاح النسخة ولم يُنفّذ آليًا. كما أن RPO اليومي وRTO 15–30 دقيقة تقديرات تشغيلية وليست قياسات على جهاز العميل الحالي.

**المطلوب:** restore drill على جهاز ثانٍ مع استيراد المفتاح، فحص البيانات والفواتير والحركات والمستخدمين والأجهزة، وتسجيل RPO/RTO الفعليين. لا يكفي نجاح backup job وحده.

### F-DEP-010 — فحص الثغرات المعروفة في الاعتماديات غير مثبت في CI

**Severity:** Medium كفجوة تحقق، وليس Vulnerability مثبتة  
**Confidence:** High بخصوص workflow؛ Low بخصوص حالة CVEs  
**Status:** Unverified

الـworkflow ينفّذ تثبيتًا وفحوص static/tests/build، لكنه لا يحتوي `pnpm audit` أو `pip-audit` أو SCA ظاهرًا. الاعتماديات مثبتة الإصدارات في `apps/api/pyproject.toml` وملفات pnpm. لم أتمكن من قراءة GitHub Dependabot/Code Scanning alerts عبر صلاحيات الأداة، لذلك **لا أزعم وجود CVE مفتوح أو عدم وجوده**.

**المطلوب:** تشغيل SCA موثوق على lockfiles، التحقق من الترخيص، وإضافة سياسة triage وتحديثات أمنية دورية، مع عدم إجراء تحديث عشوائي لكل مكتبة.

---

## 6. نقاط قوة مثبتة

### البيع ودفتر المخزون

- `sales_service.create_sale` يجمع إنشاء الفاتورة والعناصر والتخفيض من الدفعات FEFO وحركات المخزون والدفع والتدقيق وoutbox في معاملة واحدة.
- استخدام قفل `FOR UPDATE` على الدفعات يمنع بيع نفس الرصيد بالتوازي دون تزامن.
- مسار البيع يستخدم idempotency key وبصمة للطلب؛ إعادة الطلب المطابق تعيد الفاتورة الأصلية.
- `apps/api/tests/test_wave1_offline_sale.py` يمنع كل الاتصالات غير loopback خلال الاختبار ويثبت 12 عملية بيع محلية مع retries دون محاولات إنترنت؛ خصم المخزون كان 24 وحدة بالضبط.

### المرتجعات والحسابات

- `return_service.create_return` يقفل الفاتورة الأصلية بـ`FOR UPDATE`، ويمنع إرجاع أكثر من المباع، ويعيد البضاعة إلى دفعة مرتبطة بالمرتجع، ويسجل الاسترداد عبر payment ledger.
- `payment_service.record` لا يقوم بcommit مستقل؛ المستدعي يضم الحركة المالية ضمن معاملة البيع/المرتجع.
- توثيق COGS snapshot في `invoice_items.unit_cost` يمنع تغيير تكلفة فواتير تاريخية عند تعديل سعر دفعة لاحقًا.

### IAM وعزل الفروع

- `authorization_service.py` يجمع حساب الصلاحيات الفعلية ومصدرها ووقت انتهاء الاستثناء.
- `iam_guard.py` يمنع تفويض صلاحيات لا يملكها المدير المفوض، ويمنع إدارة حساب أعلى امتيازًا أو خارج الفروع المسموح بها.
- `test_iam_escalation.py` يغطي محاولات تصعيد الصلاحيات وتوسيع الفروع.
- `branch_access.py` مركزي ويغطي customer IDs وغيرها؛ توجد اختبارات عزل فرعي.

### أمن التطبيق

- JWT RS256 مع issuer/audience/expiry/type checks وإبطال عبر token version في المسارات التي فُحصت.
- CSRF double-submit للعمليات المغيّرة، مع فحص AST في `docs/phase3-acceptance.md` لاشتراط CSRF على POST/PUT/PATCH/DELETE مع استثناءات ما قبل المصادقة المحددة.
- `keystore.py` يستخدم DPAPI/Keychain في الإنتاج ويرفض الرجوع إلى development keystore في وضع الإنتاج.
- Electron main window يستخدم context isolation وnode integration disabled وsandbox، مع تقييد فتح النوافذ والتنقل الخارجي.
- Docker Compose يربط PostgreSQL وRedis على `127.0.0.1` فقط.

### المخزون والمشتريات — باستثناء F-BIZ-002

- `purchase_service.receive` يستخدم inventory receiving primitive، يحول packaging level إلى أصغر وحدة، وينشئ batch وmovement ويحدّث cache داخل معاملة واحدة.
- فحص الكمية التراكمي واختبار 15+15 لأمر 20 موجودان، لكنهما لا يغطيان replay دون مفتاح أو التزامن؛ لذلك لا يلغيان F-BIZ-002.
- تسوية batch تسجل سببًا وحركة مخزنية وaudit.

## 7. الأداء والاستقرار — الأدلة المتاحة

ملفات `tools/release-prep/results` ليست قياسًا أُعيد على جهاز الإصدار الحالي، لكنها نتائج تجريبية مفيدة على بيانات اصطناعية.

### Benchmark بتاريخ 31 أكتوبر 2026

`scale_results_20261031T232934.json` — 25,000 دواء و20,000 فاتورة:

| المسار | P95 | الملاحظة |
|---|---:|---|
| Barcode scan | 4.0 ms | أقل من 50 ms target |
| Search exact | 9.8 ms | أقل من 100 ms target |
| Search fuzzy | 8.5 ms | أقل من 100 ms target |
| Search miss worst-case | 161.1 ms | حد worst-case الموثق 500 ms، وليس interactive target |
| Full sale | 75.4 ms | أقل من 1 s target |
| Daily report | 21.7 ms | أقل من 3 s target |
| 60-day report | 409.0 ms | أقل من 3 s target |
| Stock report | 200.0 ms | أقل من 3 s target |
| Stocktake lines | 624.8 ms | أقل من 1 s target |

هذه قياسات service-layer وتستثني HTTP/JWT/CSRF حسب `tools/release-prep/scale_test.py:6–16`. لا تثبت الأداء على جهاز صيدلية منخفض المواصفات.

### Crash/recovery test

`crash_results_20261027T030300.json`: 50 تجربة (25 power + 25 client)؛ كل التجارب متسقة، وفحوص:
- invoice without movements = 0
- movement without invoice = 0
- invoice/movement mismatch = 0
- inventory cache drift = 0
- batch ledger equation = 0

هذه نتيجة جيدة، لكنها لا تغطي كامل سلوك Windows/UPS/قاعدة البيانات الحية أو الاستعادة من قرص خارجي.

---

## 8. Coverage Ledger حسب المراحل

الحالات أدناه تصف ما فُحص في هذه المراجعة، ولا تعني أن المشروع كله اجتاز المرحلة.

| Phase | المجال | حالة المراجعة | ملخص |
|---|---|---|---|
| 0 | Repository / CI baseline | Reviewed | SHA وCI متطابقان؛ ثلاث Jobs ناجحة |
| 1 | Architecture & codebase | Partial | المجلدات والطبقات ونقاط الدخول ومسارات حساسة فُحصت؛ لم تُقرأ كل الملفات سطرًا بسطر |
| 2 | Functional/business logic | Partial | وحدات البيع والمشتريات والعملاء والمخزون والمرتجعات تمت مراجعتها بعمق متفاوت |
| 3 | POS critical path | Partial / reviewed core service | بيع ذري وFEFO وidempotency واختبارات offline؛ UI/Hardware E2E غير مثبت |
| 4 | Customers | Reviewed with Finding | CRUD/branch scope/PII ومسار detail؛ F-SEC-001 |
| 5 | Catalog / DDI | Reviewed with Gaps | سير provenance موجود؛ production catalog وDDI artifact الخارجي غير متاحين للفحص الكامل |
| 6 | Inventory / purchases / finance | Reviewed with Finding | البيع والتسوية والمرتجع والشراء فُحصت؛ F-BIZ-002 في الاستلام |
| 7 | Database / migrations | Partial | CI يثبت migration up/down/re-up؛ لم تتم مراجعة كل schema object/data state على بيئة تشغيل |
| 8 | Auth / authorization / security | Partial with Finding | JWT/CSRF/IAM/branch/Electron مختارة؛ F-SEC-001؛ لا يوجد pen test كامل |
| 9 | Offline / sync / recovery | Partial | POS offline اختُبر؛ لا يوجد cloud sync حسب نطاق المنتج؛ cross-device restore غير مثبت |
| 10 | Integrations | Reviewed with Gap | ETA/EDA simulator فقط؛ printer hardware acceptance غير مكتمل |
| 11 | UI/UX | Partial | POS/customer/purchases screens وRTL guards؛ لا توجد جلسة usability فعلية أو browser E2E شامل |
| 12 | Testing | Partial | 1,391 API tests + JS tests؛ لا Desktop/Mobile E2E ولا coverage report ظاهر |
| 13 | Performance/reliability | Partial | synthetic benchmarks و50 crash scenarios؛ target-device measurements غير مثبتة |
| 14 | Deployment/operations | Reviewed with Gaps | CI Linux؛ Windows package/signing/current-SHA acceptance غير مثبت |
| 15 | Dependencies/repository hygiene | Partial | pinned dependencies وrepo tree؛ SCA/CVE status غير متحقق |

### Component status

| المكون | الحالة |
|---|---|
| Authentication / session / CSRF | Partial reviewed; لم يظهر خلل مؤكد في الأجزاء المختارة |
| RBAC / IAM escalation | Reviewed selected paths; اختبارات منع التصعيد موجودة |
| Branch isolation | Reviewed selected paths; اختبارات موجودة |
| POS / sales ledger | Reviewed core path; قوي، مع ضرورة اختبار واجهة وأجهزة |
| Inventory / batches / FEFO | Partial reviewed; لم يظهر خلل في المسارات المختارة |
| Purchase receiving | Reviewed with Finding F-BIZ-002 |
| Customer details / PII | Reviewed with Finding F-SEC-001 |
| Returns / payments | Partial reviewed; invoice lock and shared transaction pattern present |
| Egyptian catalog | Not verified as production package |
| DDI | Partial; clinical coverage/package incomplete evidence |
| ETA / EDA | Not production-ready; simulator/stub |
| Backup local / DB restore drill | Partial pass; cross-device restore unverified |
| Web UI | Partial; no full browser E2E |
| Desktop/Electron | Partial; security controls inspected, installer acceptance unverified |
| Android mobile | Not verified on device; excluded from workspace/CI |
| Printing / scanner / cash drawer | Code/tests present, actual model/device acceptance pending |
| Reporting / analytics / notifications | Partial; existence checked, not every report/query/event path audited |
| External vulnerability scan | Not verified |

---

## 9. Production Readiness Scorecard

| المجال | الحالة | السبب المختصر |
|---|---|---|
| Architecture | CONDITIONAL PASS | بنية monorepo واضحة، لكن ملفات POS كبيرة وتحتاج فصلًا تدريجيًا؛ مراجعة جزئية |
| Core Functionality | FAIL | استلام المشتريات قابل للتكرار دون مفتاح في واجهة الويب |
| POS | CONDITIONAL PASS | معاملة ذرية وFEFO/idempotency/offline test؛ UI/hardware timing غير مثبت |
| Customers | FAIL | PII تظهر مع صلاحية customers.view العامة |
| Products & Catalog | NOT VERIFIED | لا حزمة مصرية إنتاجية قابلة للفحص ضمن Git |
| Inventory | CONDITIONAL PASS | ledger/batches/cache وFEFO، لكن مرتبط بخطر PO receiving |
| Purchases & Suppliers | FAIL | F-BIZ-002 |
| Financial Integrity | CONDITIONAL PASS | snapshots وpayment ledger؛ لم تُراجع كل التقارير والعمليات على live data |
| Database | CONDITIONAL PASS | migrations CI ناجحة، مراجعة schema جزئية |
| Authentication | CONDITIONAL PASS | JWT/CSRF/session checks مختارة؛ لا pen test شامل |
| Authorization | FAIL | صلاحية العملاء لا تفصل بيانات PII |
| Security | FAIL | F-SEC-001، وSCA/pen-test غير متحققين |
| Offline & Sync | CONDITIONAL PASS | بيع offline مثبت؛ cloud sync مؤجل بقرار المنتج |
| Integrations | FAIL إذا كانت ETA/EDA مطلوبة | محاكيات وHTTP stubs |
| UI / UX | NOT VERIFIED | لا browser E2E/ميداني كامل للإصدار الحالي |
| Testing | CONDITIONAL PASS | CI قوي وواسع، لكنه لا يغطي desktop/mobile/device E2E |
| Performance | CONDITIONAL PASS | synthetic results جيدة؛ target hardware غير مقاس |
| Reliability | CONDITIONAL PASS | crash tests جيدة؛ cross-device recovery غير مثبت |
| Deployment | FAIL لنسخة Windows الحالية | لا بناء/signing/acceptance مثبت من SHA الحالي |
| Monitoring & Backup | CONDITIONAL PASS | backup/health/drill موجود؛ جهاز ثانٍ غير مختبر |
| Maintenance | NOT VERIFIED | pins موجودة؛ SCA/CVE status غير متحقق |

---

## 10. خطة المعالجة — Waves

### Wave 0 — Release Blockers

| Task | الأولوية | المكونات | المطلوب والقبول |
|---|---|---|---|
| W0-01 Fix F-BIZ-002 | P0 | `purchases/page.tsx`, `api.ts`, `routers/purchases.py`, `purchase_service.py`, migration/tests | idempotency إلزامي + PO/item row lock أو atomic conditional update + DB guard؛ replay/concurrency tests تمر |
| W0-02 Fix F-SEC-001 | P0 | permissions matrix, customer router/service/DTO, tests, web customer views | فصل PII permission وحجب افتراضي؛ كل دور يحصل على الحد الأدنى اللازم؛ لا تسريب عبر detail/list/export |
| W0-03 Release-scope declaration | P0 | README, installer, compliance docs | تحديد هل ETA/EDA وMobile إلزاميان في أول إصدار أم لا؛ لا تسويق محاكي كتكامل حقيقي |
| W0-04 Windows release artifact | P0 | GitHub Actions, `apps/desktop`, `installer/` | بناء المثبّت من SHA الإصدار، توقيع، SHA256، clean install/upgrade/restore smoke |

### Wave 1 — Core Business Reliability

| Task | الأولوية | المكونات | المطلوب والقبول |
|---|---|---|---|
| W1-01 PO receiving regression matrix | P0 | purchase service/tests | تغطية partial receive، replay without key، same/different keys، concurrent sessions، duplicate batch number، cancel-vs-receive |
| W1-02 Physical POS acceptance | P1 | POS/printing/scanner/cash drawer | بيع نقدي/بطاقة، طباعة عربية، درج النقد، ماسح 1D/2D، انقطاع الشبكة والكهرباء |
| W1-03 Financial reconciliation | P1 | reports/payment/cash sessions/returns | مطابقة الفواتير والحركات والمدفوعات والصندوق وتقارير الأرباح بعد البيع والمرتجع والخصم والآجل |

### Wave 2 — Security & Data Integrity

| Task | الأولوية | المكونات | المطلوب والقبول |
|---|---|---|---|
| W2-01 PII access matrix | P0 | customer API + role permissions | صلاحيات PII منفصلة، audit access، واختبارات كل role |
| W2-02 Dependency SCA | P1 | pnpm/pip lockfiles, CI | SCA متكرر، triage للـCVE، ترخيص الاعتماديات، وقرار موثق لكل finding |
| W2-03 Security verification | P1 | Auth/IAM/branch/file handling | اختبار API مباشر لـIDOR/BOLA، session revocation، CSRF، rate limit، secrets/logging، وreview مستقل |

### Wave 3 — Offline & Operational Reliability

| Task | الأولوية | المكونات | المطلوب والقبول |
|---|---|---|---|
| W3-01 Cross-device restore | P0 | backup_service/installer/keystore | استعادة على Windows نظيف باستخدام recovery key؛ مقارنة counts/fingerprints وRPO/RTO مسجلين |
| W3-02 Power-loss field drill | P1 | DB/installer/UPS | قطع طاقة مضبوط على جهاز اختبار؛ لا orphan invoice/movement؛ startup recovery واضح |
| W3-03 Backup monitoring | P1 | backup health/dashboard/scheduler | تجربة backup failure وsecondary failure وdisk low وstale backup، والتنبيه يصل للمشغل |

### Wave 4 — Product Experience & Performance

| Task | الأولوية | المكونات | المطلوب والقبول |
|---|---|---|---|
| W4-01 Egyptian catalog release | P1 | catalog import/data release | source/license/version/hash/update date وdedup/GTIN checks؛ بيانات تجريبية لا تختلط بالإنتاج |
| W4-02 DDI clinical coverage | P1 | external DDI runtime + service + UX | release artifact متحقق، coverage report، pharmacist review، clear incomplete status |
| W4-03 Fast POS usability | P2 | POS page | قياس scan-to-display والبيع من أول مسح حتى receipt، واختبار موظف حقيقي؛ عدم تغيير ما ثبت نجاحه دون سبب |
| W4-04 Arabic search benchmark | P2 | catalog service/indexes | قياس API كاملًا على الجهاز المستهدف مع exact/fuzzy/miss؛ إبقاء p95 targets المعتمدة |

### Wave 5 — Long-Term Maintainability

| Task | الأولوية | المكونات | المطلوب والقبول |
|---|---|---|---|
| W5-01 Desktop/mobile CI separation | P1 | workflows | Linux web + Windows installer job + Android Gradle/Jest/typecheck job؛ كل job يطبع artifact SHA |
| W5-02 Component decomposition | P2 | `apps/web/src/app/(app)/pos/page.tsx` وغيرها | فصل تدريجي حسب domain/hooks/components مع اختبارات regression، لا إعادة كتابة واسعة |
| W5-03 Operations handbook | P2 | docs/installer | إجراءات تفعيل، ترقية، rollback، backup/restore، lost device/key، دعم الأعطال |

---

## 11. Final Release Gate

**القرار: NOT READY.**

لا يتغير الحكم إلى `CONDITIONALLY READY` قبل:

1. إغلاق F-BIZ-002 مع اختبار replay وconcurrency على PostgreSQL.
2. إغلاق F-SEC-001 واختبارات منع PII عبر كل واجهات العملاء والتصدير.
3. إما إكمال ETA/EDA الحقيقية أو تحديدها صراحة خارج نطاق الإصدار وإخفاء أي ادعاء بالاتصال الفعلي.
4. إصدار Windows installer من نفس SHA، توقيعه، واختباره على جهاز نظيف مع استعادة.
5. حسم نطاق Mobile: إذا كان ضمن المنتج، اجتياز Android device gates؛ وإلا إعلان أنه غير متاح في الإصدار التجاري.
6. إتمام restore على جهاز ثانٍ وقبول العتاد الفعلي للصيدلية.
7. توفير نسخة إنتاجية قابلة للتحقق من catalog/DDI أو تحديد واضح للبيانات التي يجب على الصيدلية استيرادها وما الذي لم تتم مراجعته سريريًا.

## 12. ما لم يتم إثباته بعد

- لا توجد إعادة تشغيل محلية للـCI في هذه الجلسة؛ اعتمدت على سجلات GitHub Actions.
- لا يوجد اختبار هجومي مستقل/اختبار اختراق كامل.
- لا توجد بيانات إنتاج أو جهاز صيدلية أو طابعة/ماسح فعلي في بيئة المراجعة.
- لم يتم فحص ملف DDI runtime الخارجي الحالي أو إثبات تحديثاته ومراجعاته السريرية.
- لم يتم فحص حزمة catalog المصرية الإنتاجية على جهاز مثبت.
- لم يتم تنفيذ Android build/physical device verification.
- لم يتم بناء وتوقيع Windows installer من Commit `53af013` داخل CI المشار إليه.
- لم يتم تنفيذ restore إلى جهاز Windows ثانٍ.
- لم يتم التحقق من GitHub Dependabot/Code Scanning alerts؛ لا يوجد ادعاء بعدم وجود CVEs.
- لم تُراجع جميع الملفات وكل endpoints وكل تقارير التحليل سطرًا بسطر؛ جدول التغطية يبيّن ما فُحص وما بقي جزئيًا.

**لم يتم تغيير أي ملف في المستودع أو إنشاء أي commit أو تعديل قاعدة البيانات.** هذا التقرير ملف منفصل خارج المستودع، ويمكن استخدامه كأساس لبدء Wave 0 بعد موافقة مستقلة على تنفيذ الإصلاحات.

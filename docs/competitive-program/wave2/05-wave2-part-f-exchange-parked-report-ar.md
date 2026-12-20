# Wave 2 — الجزء و: الاستبدال وتعليق البيع (B19 / B18)

| البند                      | القيمة                                                                                                                                       |
| -------------------------- | -------------------------------------------------------------------------------------------------------------------------------------------- |
| النطاق                     | B19 (الاستبدال) → B18 (تعليق البيع). **حركات الدرج (B-16) ليست هنا**: تقريرها `04-wave2-part-e-drawer-movements-report-ar.md` وهو للمالك     |
| القاعدة                    | `origin/launch-audit` عند `9790af8` (درج المالك) مدموجًا مع شجرة عملنا `a4156352`                                                            |
| الحالة                     | مكتمل داخل الـAPI وقاعدة البيانات. لا واجهة ويب ولا موبايل لهذين المعلمين بعد                                                                |
| الهجرات                    | `20261210000200` (الاستبدال)، `20261210000300` (المعلَّق)، `20261210000400` (مفتاح الاسم الموحَّد — أُعيد ترقيمه) + ملف down مقرون لكل واحدة |
| RBAC                       | 54 صلاحية / 144 منحة، مولَّدة من `packages/shared/src/permissions.ts`                                                                        |
| `SUPPORTED_SCHEMA_VERSION` | `20261210000400`                                                                                                                             |

## 0. المصالحة مع درج المالك

المالك دفع `9790af8` وفيها درجه (`cash_movements`، `cashier.cash_movement`، قائمة الأسباب، `E-CSH-003/004`) بينما كنا نبني الجزء نفسه. القرار: **درجه هو الوحيد**.

- حُذف من شجرتنا: هجرة `20261210000100_cash_drawer_movements` وملف الـdown، `services/drawer_service.py`، مسارا `/cashier/drawer-movements` و`/cashier/sessions/{id}/movements` الخاصان بنا، صلاحية `cashier.drawer_movement`، الرموز `E-CSH-005` و`DRAWER_*`، `CashDrawerMovement`، و`tests/test_drawer_w2.py`. نافذة الويب للدرج هي نافذته (`cashier/page.tsx`, `CashSessionSummary`).
- الاستبدال والتعليق **لم يكونا يلمسان جدول الدرج** (كانت الإشارة إليهما نصًّا في التوثيق فقط)، فلم يُعَد توجيه أي مسار أو شكل طلب/استجابة. ما تغيّر فعليًا: `cashier_service.session_summary` و`day_report` صارا يحملان أرقام الدرج من دالته وحدها.
- **لا ازدواج في تقرير Z:** النقد المتوقع له صيغة واحدة فقط `opening_float + صافي نقد المدفوعات − مصروفات النقد + Σ(حركات cash_movements)`؛ أُسقطت مفاتيحنا `drawer_pay_in/pay_out/drawer_net` وبقيت مفاتيحه `cash_in_*/cash_out_*` و`drawer_cash_in/out`. وإسهامنا الوحيد المضاف هو سطر الاستبدال: `exchange_sales` و`refunds_exchange` داخل `total_sales`/`total_refunds` مرة واحدة، والاستبدال يدخل أيضًا في استعلام إعفاء الدين (`method IN ('credit','exchange')`).
- **الترقيم:** هجرتنا `20261209000100_medication_name_key_unicode` كانت تصطدم برقم هجرته، فنُقلت إلى `20261210000400` (مع ملف down) وتحدّثت كل الإشارات إليها: `SUPPORTED_SCHEMA_VERSION`، `packages/db/README.md`، وشرح `medication_names.py`. هجرته `20261209000100_drawer_cash_movements` بقيت كما هي.
- **RBAC:** أُعيد توليد `packages/db/seeds/rbac_seed.sql` من المولّد: **54 صلاحية / 144 منحة** على قاعدة جديدة، والعددان مشتقّان في الاختبارات لا مكتوبان حرفيًا.

## 1. ما أُنجز — B19 الاستبدال

- `payments.chk_payment_method` يقبل `exchange`؛ جدول `exchanges` يربط `return_id` بـ`new_invoice_id` (فريدان) ويحمل `exchange_credit`, `difference`, `settlement_method`؛ و`returns.exchange_credit` يفصل الجزء الذي لم يُدفع نقدًا عن إجمالي الإشعار.
- قيود القاعدة: `exchange_credit` بين 0 و`returns.total`، و`difference = new_total - return_total`، فلا يمكن إدخال صف متناقض من أي مسار.
- `services/exchange_service.py`: يرفض استبدالًا بطرف واحد (`E-EXC-002`)، أو فاتورة غير مسدَّدة على الكاشير (`E-EXC-001`)، أو فرقًا غير مغطّى (`E-EXC-003`).
- الترتيب داخل معاملة واحدة: مرتجع مؤجَّل التسوية → فاتورة بديلة → `settle_refund` → صف `exchanges` → تدقيق `exchange.created` → commit واحد.
- `sales_service.create_sale` يقبل `exchange_credit_available` ويطبّق الائتمان أولًا كبند دفع بطريقة `exchange`، فيبقى `invoices = SUM(payments)` صحيحًا. الطريقة مستثناة من `SALE_PAYMENT_METHODS` فلا تُستخدم كوسيلة دفع في نقطة البيع.

## 2. ما أُنجز — B18 تعليق البيع

- جدول `parked_sales`: `cart JSONB`, `line_count`, `expected_total`, `currency_code`, `status` (`parked`/`resumed`/`cancelled`)، أوقات الانتقالات، `resumed_invoice_id`، وقيود دورة حياة في `CHECK`.
- `services/parked_sale_service.py`: `park` (تحقق `E-PRK-002`)، `list_parked`, `get_parked`, `resume` (`E-PRK-001` إن لم تكن معلَّقة؛ ربط اختياري بفاتورة مُتحقَّق منها)، `cancel`. المسارات تحت `/api/v1/pos/parked`، وكل انتقال حالة مُدقَّق (`parked_sale.parked|resumed|cancelled`).
- التعليق لا يحجز مخزونًا: لقطة سلة فقط، فلا يتغيّر المتاح في التقارير.

## 3. الاختبارات والأدلة

كل الأرقام من تشغيل فعلي في هذه البيئة: PostgreSQL **17.10**، قاعدة `pharmaos_qa_1`، Python 3.12، عميل `psql/pg_dump` 17.

| الأمر                                                                                                                                                                                                                                                     | النتيجة                                                                              |
| --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ |
| `DATABASE_URL=… bash packages/db/scripts/verify-up-down.sh`                                                                                                                                                                                               | `OK: up/down/re-up verified for 65 migration(s)` (UP ثم DOWN عكسي ثم CLEAN ثم RE-UP) |
| `pytest tests/test_wave2_money_paths.py tests/test_exchange_w2.py tests/test_parked_sales_w2.py tests/test_drawer_movements_w2.py tests/test_rbac.py tests/test_rbac_seed_parser.py tests/test_backup.py tests/test_backup_restore_cluster.py -q`         | **57 passed**                                                                        |
| `pytest tests/test_backup.py tests/test_audit_regressions.py tests/test_backup_api.py -q`                                                                                                                                                                 | 38 passed                                                                            |
| `pytest tests/test_seed.py tests/test_permissions_audit.py tests/test_reports_loyalty_discount.py tests/test_returns_m7.py tests/test_receivables_w2.py tests/test_store_credit_w2.py tests/test_discount_w2.py tests/test_split_payments_w2.py -q`       | 68 passed                                                                            |
| `pytest tests/test_migrations_runner.py tests/test_pg_bin.py tests/test_pos_api.py tests/test_pos_discount_vat.py tests/test_mobile_screen_coverage.py tests/test_mobile_read.py tests/test_mobile_redaction_snapshots.py -q`                             | 41 passed                                                                            |
| `pytest tests/test_catalog.py tests/test_catalog_io.py tests/test_inventory.py tests/test_inventory_api.py tests/test_inventory_fixes_m1.py tests/test_cost_snapshot_backfill.py tests/test_price_precision.py tests/test_purchase_price_precision.py -q` | 100 passed                                                                           |
| `pytest tests/test_reports_m1..m5 tests/test_restore_review_wiring.py tests/test_financial_redaction_single_source.py -q`                                                                                                                                 | 63 passed                                                                            |
| `pytest tests/test_review2_discount_governance.py tests/test_review3_hardening.py tests/test_hardening_m11.py tests/test_hardening_m8.py tests/test_security_audience_schema.py tests/test_till_gateway.py tests/test_client_identity.py -q`              | 79 passed                                                                            |
| `pytest tests/test_mobile_api.py … test_mobile_session_cases.py -q` (9 ملفات)                                                                                                                                                                             | 94 passed                                                                            |
| `pytest tests/test_wave1_*.py -q` (8 ملفات)                                                                                                                                                                                                               | 40 passed                                                                            |
| `pytest tests/test_financial_cost_gate.py tests/test_purchases_po_m2.py -q`                                                                                                                                                                               | 26 passed                                                                            |
| `pnpm --filter @pharmaos/web typecheck / lint / test / check:i18n`                                                                                                                                                                                        | 0 / 0 / 5 passed / `i18n gate OK — 1430 keys … 16 alert rules`                       |
| `apps/mobile`: `pnpm install --no-frozen-lockfile && tsc --noEmit`                                                                                                                                                                                        | 0 أخطاء                                                                              |

اختبارات مسار المال الأربعة بقيت ووُجِّهت إلى مساره: سباق سحبين متزامنين على `POST /cashier/sessions/{id}/movements` (سحب واحد يمرّ والثاني يُرفض بـ`E-CSH-003` والنقد المتوقع لا يصير سالبًا)، حساب ائتمان الاستبدال (`LEAST`)، استبدال مرفوض لا يترك مرتجعًا ولا حركة مخزون، وسلة معلَّقة لا تُستأنف مرتين ولا تُباع بعد نفاد المخزون.

## 4. القرارات المتخذة بالتفويض

| #   | القرار                                                                                       | السبب                                                                              |
| --- | -------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------- |
| D47 | طريقة دفع باسم `exchange` لبنود الاستبدال، مستثناة من طرق البيع                              | يحفظ ثابت `invoices = SUM(payments)` ويمنع استخدامها كوسيلة دفع                    |
| D48 | قيود الاستبدال (`LEAST`/`difference`) في القاعدة لا في Python فقط                            | لا يمكن إدخال صف متناقض حتى من مسار مستقبلي                                        |
| D49 | استبدال كامل داخل معاملة واحدة مع `commit=False` في الخدمتين                                 | لا ائتمان معلّق ولا مرتجع بلا فاتورة بديلة عند الفشل                               |
| D50 | تعليق البيع لا يحجز مخزونًا (لقطة سلة فقط)                                                   | التعليق ليس بيعًا ولا حجزًا؛ الحجز يغيّر المتاح في التقارير. مسجَّل كفجوة          |
| D51 | تسجيل `parked_id` في `branch_access` بدل تمرير `branch_id` من العميل                         | الحارس يستنتج الفرع من الصف، فلا يُصدَّق عنوان يرسله العميل                        |
| D52 | `SUPPORTED_SCHEMA_VERSION` = آخر هجرة، والأعداد في اختبارات النسخ الاحتياطي مشتقّة من البذرة | العدد الحرفي كسر الاختبار فعلًا عند إضافة صلاحية                                   |
| D55 | درج المالك (`cash_movements` + `cashier.cash_movement`) هو الوحيد، ودرجنا يُحذف بالكامل      | خطان متوازيان لنفس الميزة: واحد فقط يبقى، وإلا ازدوجت أرقام النقد المتوقع وتقرير Z |

## 5. ما لم يُتحقَّق منه بعد

- **لم تُشغَّل مجموعة API كاملة في نداء واحد** (حدّ زمن التشغيل في هذه البيئة 120 ثانية للأمر، ومجموعة الـAPI كلها أطول من ذلك): شُغّلت 51 ملفًا في مجموعات أعلاه كلها خضراء. الملفات التي لم تُشغَّل في هذه الجولة تشمل `test_purchases_m1.py`, `test_prescriptions_m8.py`, `test_printing_m9.py`, `test_ereceipt_m10.py`, `test_pki_service.py`, `test_stocktake_m2.py`, `test_shelf_location_*.py`, `test_shortages_m4.py`, `test_substitutes_strength_form_w1.py`, `test_users_admin.py`, `test_query_plans.py`, `test_return_lock.py`, `test_returns_cost_integrity.py`, `test_notifications_m7.py`, `test_installation_state.py`, `test_setup_complete_auth.py`, `test_license_gate_m2.py`, `test_rate_limit.py`, `test_upload_cap.py`, `test_vat_m6.py`, `test_numbering_idempotency.py`, `test_pack_serials_m3.py`, `test_skeleton_sale.py`, `test_penny_split_property.py`, `test_tt_events_m11.py`, `test_ddi_*.py`, `test_compliance_fail_closed.py`, `test_expenses_m9.py`, `test_health_ready.py`, `test_maintenance_lock.py`, `test_jwt.py`, `test_passwords.py`, `test_crypto.py`, `test_config*.py`, `test_keystore_read_failure.py`, `test_cookie_secure_guard.py`, `test_audit.py`, `test_alerts_m6.py`, `test_branch_*.py`, `test_business_date.py`, `test_customers_m5.py`, `test_ddi_*`, `test_loyalty_constant_parity.py`, `test_restore_review_wiring.py` (شُغِّل). التشغيل الكامل يحتاج جلسة أطول.
- **لا اختبار تزامن حقيقي بخيطين منفصلين:** سباق السحبين يُختبر بطلبين متزامنين على نفس العملية (asyncio)، لا بعمليتين. قفل الصف `FOR UPDATE` موجود في الخدمتين.
- **لا واجهة** لاستبدال أو تعليق بيع (ويب/موبايل) — خارج نطاق هذا القطع.
- **لا طابعة ولا درج نقود فعلي**، ولا فتح فيزيائي للدرج عند الحركة.
- `D50`: لا اختبار لاستئناف سلعة نفدت بعد التعليق (يُغطّى جزئيًا في اختبار مسار المال الرابع).

## 6. التالي

واجهة الاستبدال والتعليق، ثم اختبار تزامن بعمليتين للدرج، ثم ربط الاستبدال بحجز المخزون إن قرر المالك أن التعليق يحجز.

# Wave 1 — التثبيت والتحديثات والرجوع (Installer & Updates)

## 1. توقيع رقمي

- `installer/verify-signature.ps1` يقرأ توقيع Authenticode ويطبع الموضوع والبصمة والمُصدر.
- `installer/build-installer.ps1` صار يشغّل هذا الفحص بعد بناء `Setup.exe`، ويرفض
  **بناء الإصدار** (`PHARMAOS_RELEASE=1`) إذا لم يكن التوقيع `Valid`.
- `apps/desktop/electron-builder.yml` يوقّع تلقائيًا عند توفير
  `CSC_LINK` + `CSC_KEY_PASSWORD` (أو شهادة في مخزن ويندوز عبر
  `PHARMAOS_SIGNING_SUBJECT`)، مع ختم زمني RFC 3161 من جهة البناء فقط.
- **غير مُثبت:** لم يُبنَ مثبّت موقّع فعليًا هنا (يحتاج شهادة + ويندوز). البوابة
  جاهزة وتفشل بأمان، لكن التوقيع نفسه مسؤولية شهادة الشراء.

## 2. لا فقد بيانات أثناء الترقية

البيانات (pgdata/backups/logs/license-store) في `%ProgramData%\PharmaOS` خارج
مجلد التثبيت، و`install-steps.ps1` يعيد ضبط صلاحياتها فقط. لم يُضف أي شيء يحذفها،
و`uninstall-steps.ps1` يبقيها كما هي.

## 3. Preflight للترقية

`pharmaos-api migrate --preflight-only` يطبع: الترقيات المعلّقة، إصدار المخطط
الحالي، مساحة القرص، وهل النسخة الإلزامية مطلوبة. هذا ما يُشغَّل قبل أي تحديث
على جهاز حقيقي.

## 4. الرجوع إلى الإصدار السابق

`installer/rollback-update.ps1` (افتراضيًا Dry-run يطبع الخطة فقط):

1. إيقاف التطبيق و PostgreSQL.
2. استعادة النسخة المسجّلة في `upgrade_state.json` عبر `pharmaos-api backup restore`
   (استعادة على مستوى العنقود مع تحقق مسبق و`pgdata.previous`).
3. إعادة تثبيت الإصدار السابق (`-Installer <setup.exe>`).
4. التحقق: `/api/v1/health/ready` يرجّع المخطط القديم.

الترقية الفاشلة داخل التشغيل نفسه تُلغى تلقائيًا: كل migration في معاملة واحدة
مع سطر الإصدار داخلها، فلا يوجد "مطبّق وغير مسجّل".

### ملاحظة لمن يكتب down migration يعيد دالة

إذا كان الـ up قد استبدل دالة، فإن الـ down يجب أن يستخدم
`CREATE OR REPLACE FUNCTION` وليس `CREATE FUNCTION`: عند تنفيذ الـ down تكون
الدالة موجودة أصلًا، فيفشل النص المنسوخ من الـ migration الأصلي بالخطأ
`function ... already exists with same argument types`. التفصيل في
`packages/db/README.md`.

## 5. حزمة الدعم

`pharmaos-api support-bundle --out <zip>` تجمع: السجلات (بعد تنقية كل سطر يحتوي
كلمة سر/توكن/مفتاح/شهادة)، حالة النسخ، إيصال الترقية، تقرير صحة النظام،
وأسطر الإصدارات. لا تُضمَّن قاعدة البيانات ولا المخزن السري ولا أي ملف بيئة.

## 6. مراقبة الإقلاع

`apps/desktop/src/runtime/orchestrator.ts` صار يقرأ `/api/v1/health/ready` بعد
تشغيل الخدمات: إذا لم تكن القاعدة على المخطط المتوقع (أو رُفضت الترقية بسبب فشل
النسخة) يتوقف الإقلاع برسالة تحمل السبب ومسار السجلات، بدل نافذة تعمل على
مخطط غير مفهوم.

## 7. مصفوفة اختبارات القبول (Wave 1)

| معيار القبول                          | الحالة                                                                             | الدليل                                                                              |
| ------------------------------------- | ---------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------- |
| وردية كاملة بدون إنترنت               | **آلي**                                                                            | `test_wave1_offline_sale.py::test_full_shift_without_internet`                      |
| انقطاع PostgreSQL أثناء التشغيل       | **آلي**                                                                            | `test_wave1_crash_safety.py::test_postgres_dying_mid_sale_is_atomic_and_recovers`   |
| انقطاع الكهرباء أثناء البيع (kill -9) | **آلي**                                                                            | `test_wave1_crash_safety.py::test_power_loss_mid_sale_leaves_no_partial_invoice`    |
| استعادة بيانات على جهاز آخر           | **جزئي**: الاستعادة في قاعدة أخرى آلية؛ الجهاز النظيف يحتاج ويندوز                 | `test_wave1_backup_dr.py::test_restore_reproduces_counts_in_another_database`       |
| عدم وجود فاتورة جزئية                 | **آلي**                                                                            | اختبارا الانقطاع أعلاه + `test_wave1_upgrade_gate.py`                               |
| عدم تكرار البيع بعد إعادة المحاولة    | **آلي**                                                                            | `test_wave1_offline_sale.py` (retry بنفس المفتاح) + `test_numbering_idempotency.py` |
| نجاح الترقية والرجوع للإصدار السابق   | **آلي على مستوى البيانات** (نسخة إلزامية + ترقية + استعادة) / **يدوي** على المثبّت | `test_wave1_upgrade_gate.py` + `rollback-update.ps1`                                |
| مثبّت موقّع                           | **غير منفّذ**: يحتاج شهادة + ويندوز                                                | `verify-signature.ps1` + بوابة البناء                                               |
| طابعات / باركود / درج / UPS           | **غير منفّذ**: يحتاج جهازًا                                                        | `docs/hardware-pass-checklist-ar.md`                                                |

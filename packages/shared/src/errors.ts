/**
 * Error-code registry (CLAUDE.md: packages/shared/errors.ts).
 * Append-only — codes are added, never modified.
 *
 * The API returns these stable codes; the UI translates them per locale
 * (t(`errors.${code}`)). Kept identical to apps/api/.../errors.py.
 */

export const ERROR_CODES = {
  STOCK_INSUFFICIENT: 'E-STK-001', // المخزون غير كافٍ
  BATCH_EXPIRED: 'E-STK-002', // الدفعة منتهية/محجورة
  STOCKTAKE_INVALID_STATE: 'E-STK-003', // حالة جلسة جرد لا تسمح بالعملية
  STOCKTAKE_APPROVAL_RACE: 'E-STK-004', // تعارض تزامن أثناء الاعتماد — أعد المحاولة
  SHORTAGE_DUPLICATE: 'E-SRT-001', // الصنف مفتوح بالفعل في النواقص لنفس النوع
  SHORTAGE_INVALID_STATE: 'E-SRT-002', // حالة صنف نواقص لا تسمح بالعملية
  VALIDATION_FAILED: 'E-VAL-001',
  UNAUTHORIZED: 'E-AUTH-001',
  PERMISSION_DENIED: 'E-AUTH-002',
  ACCOUNT_LOCKED: 'E-AUTH-003', // قفل بعد محاولات فاشلة متكررة
  CSRF_FAILED: 'E-AUTH-004',
  RATE_LIMITED: 'E-AUTH-005',
  PASSWORD_CHANGE_REQUIRED: 'E-AUTH-007', // يجب تغيير كلمة المرور أولاً
  CONCURRENT_MODIFICATION: 'E-AUTH-006', // تعارض في بيانات الوصول — أعد التحميل
  USERNAME_TAKEN: 'E-USR-001',
  BARCODE_TAKEN: 'E-CAT-001',
  TRADE_NAME_TAKEN: 'E-CAT-002',
  // WAVE 3 / slice 1 — identity/packaging/price separation + catalog pipeline
  GTIN_INVALID: 'E-CAT-003',
  CATALOG_BATCH_STAGE: 'E-CAT-004',
  CATALOG_IDENTITY_MISMATCH: 'E-CAT-005',
  CATALOG_PRICE_MANAGED: 'E-CAT-006',
  CATALOG_BATCH_TRANSITION: 'E-CAT-007',
  CATALOG_BATCH_DUPLICATE_SOURCE: 'E-CAT-008',
  CATALOG_FACT_NOT_REVIEWABLE: 'E-CAT-009',
  CATALOG_BATCH_ROLLBACK_CONFLICT: 'E-CAT-010',
  // WAVE 3 / slice 3 — مسار مراجعة الصفوف المحجوزة في الكاتلوج
  CATALOG_QUARANTINE_DECIDED: 'E-CAT-011',
  CATALOG_QUARANTINE_STILL_HELD: 'E-CAT-012',
  CATALOG_QUARANTINE_ALREADY_IN_CATALOG: 'E-CAT-013',
  CATALOG_QUARANTINE_NO_MATCH: 'E-CAT-014',
  CATALOG_IMPORT_BUSY: 'E-CAT-015', // استيراد كتالوج آخر قيد التشغيل على هذا الجهاز
  CATALOG_IMPORT_RETRY_NOT_ALLOWED: 'E-CAT-016', // لا يمكن إعادة هذه المحاولة
  CATALOG_IMPORT_INTERRUPTED: 'E-CAT-017', // توقف الاستيراد قبل أن يكتمل
  CATALOG_IMPORT_FAILED: 'E-CAT-018', // فشل استيراد الكتالوج
  ERECEIPT_REJECTED: 'E-ETA-001',
  TT_REPORT_FAILED: 'E-TT-001',
  PACK_SERIAL_DUPLICATE: 'E-TT-002', // تسلسل عبوة مكرر (منتج غير ممتثل — قرار 804)
  PACK_SERIAL_MISMATCH: 'E-TT-003', // تسلسل ممسوح ليس من دفعة مصروفة في هذا البيع
  SYNC_CONFLICT: 'E-SYN-001',
  PRINTER_NOT_CONFIGURED: 'E-PRN-001', // لا توجد طابعة مهيأة على الجهاز
  PRINTER_UNREACHABLE: 'E-PRN-002', // تعذر الوصول لطابعة الإيصالات
  PAPER_NOT_THERMAL: 'E-PRN-003', // مقاس الورق ليس 80mm حرارياً
  SESSION_ALREADY_OPEN: 'E-CSH-001', // لدى الكاشير جلسة مفتوحة بالفعل
  SESSION_NOT_OPEN: 'E-CSH-002', // الجلسة ليست مفتوحة
  CASH_MOVEMENT_EXCEEDS_DRAWER: 'E-CSH-003', // الدرج لا يحوي هذا المبلغ
  CASH_MOVEMENT_REASON_INVALID: 'E-CSH-004', // السبب لا يناسب حركة النقد
  EXCHANGE_NOT_ALLOWED: 'E-EXC-001', // الفاتورة لم تُسدد على الكاشير — استخدم مرتجعًا وبيعًا جديدًا
  EXCHANGE_EMPTY: 'E-EXC-002', // الاستبدال يحتاج أصنافًا مرتجعة وأصنافًا بديلة
  EXCHANGE_DIFFERENCE_UNSETTLED: 'E-EXC-003', // فرق الاستبدال يجب تسويته
  PARKED_SALE_NOT_OPEN: 'E-PRK-001', // البيع المعلّق لم يعد مفتوحًا
  PARKED_SALE_EMPTY: 'E-PRK-002', // التعليق يحتاج سطرًا واحدًا على الأقل
  PRESCRIPTION_REQUIRED: 'E-RX-001', // الدواء يتطلب وصفة ولم تُربط
  PRESCRIPTION_EXCEEDED: 'E-RX-002', // الكمية تتجاوز المتبقي من الوصفة
  PRESCRIPTION_INVALID: 'E-RX-003', // بند الوصفة غير مطابق لهذا الصنف
  NOT_FOUND: 'E-GEN-001', // مسار/مورد غير موجود (404/405) — مغلف موحد حتى هنا
  BACKUP_KEY_EXPORT_REQUIRED: 'E-SET-001', // يجب حفظ مفتاح النسخ خارج الجهاز قبل إنهاء الإعداد
  SETUP_NOT_READY: 'E-SET-002', // الإعداد لم يكتمل بعد — أكمل الخطوات المفتوحة أولاً
  BACKUP_FAILED: 'E-BKP-001',
  BACKUP_BUSY: 'E-BKP-002',
  BACKUP_INVALID: 'E-BKP-003',
  BACKUP_RESTORE_REAUTH: 'E-BKP-004',
  MAINTENANCE_ACTIVE: 'E-BKP-005',
  BACKUP_RESTORE_FAILED: 'E-BKP-006',
  UNEXPECTED: 'E-SYS-001',
  // P4-M1 (licensing) — mirrors errors.py; statuses/HTTP mapping in the gate (M2)
  // per docs/phase4-execution-plan-licensing.md §7.
  LICENSE_REQUIRED: 'E-LIC-001', // مطلوب تفعيل الترخيص
  LICENSE_READ_ONLY: 'E-LIC-002', // انتهت فترة السماح — وضع القراءة فقط
  LICENSE_INVALID_SIGNATURE: 'E-LIC-003', // ملف الترخيص غير صالح (توقيع/بنية)
  LICENSE_DEVICE_MISMATCH: 'E-LIC-004', // الترخيص مربوط بجهاز آخر
  LICENSE_EXPIRED: 'E-LIC-005', // الترخيص منتهي
  LICENSE_TAMPER_DETECTED: 'E-LIC-006', // فشل فحص السلامة — تواصل مع الدعم
  LICENSE_STATE_ERROR: 'E-LIC-007', // حالة الترخيص غير متاحة مؤقتاً — إعادة محاولة
  LICENSE_KEY_LOST: 'E-LIC-008', // مفتاح الترخيص مفقود من الجهاز — استعادته أو الدعم
  LICENSE_KEYSTORE_UNAVAILABLE: 'E-LIC-009', // مفاتيح أمان الجهاز غير متاحة — استعادتها أولاً
  LICENSE_REVOKED: 'E-LIC-010', // الترخيص ملغى — البرنامج في وضع القراءة فقط
  DDI_ACK_REQUIRED: 'E-DDI-001', // مطلوب إقرار التداخلات الدوائية قبل إتمام البيع
  DDI_ACK_MISMATCH: 'E-DDI-002', // تغيّرت السلة بعد الإقرار — أعد فحص التداخلات
  DDI_PERMISSION_DENIED: 'E-DDI-003', // لا تملك صلاحية إقرار التداخلات الدوائية
  DDI_CHECK_FAILED: 'E-DDI-004', // تعذر إكمال فحص التداخلات
  DDI_REAUTH_FAILED: 'E-DDI-005', // فشلت إعادة المصادقة لإقرار التداخل
  DDI_ACK_INVALID: 'E-DDI-006', // توكن الإقرار غير صالح أو منتهي أو مستخدم
  DDI_REAUTH_LOCKED: 'E-DDI-007', // تم تجاوز حد محاولات إعادة المصادقة الفاشلة
  CREDIT_CUSTOMER_REQUIRED: 'E-CRD-001', // البيع الآجل يتطلب عميلًا
  CREDIT_NOT_ALLOWED: 'E-CRD-002', // الآجل غير مفعّل لهذا العميل
  CREDIT_LIMIT_EXCEEDED: 'E-CRD-003', // البيع يتجاوز الحد الائتماني
  COLLECTION_EXCEEDS_BALANCE: 'E-CRD-004', // التحصيل أكبر من رصيد العميل
  STORE_CREDIT_CUSTOMER_REQUIRED: 'E-CRD-005', // رصيد المتجر يتطلب عميلًا
  STORE_CREDIT_INSUFFICIENT: 'E-CRD-006', // رصيد المتجر لا يكفي
  DISCOUNT_APPROVAL_REQUIRED: 'E-DSC-001', // الخصم يحتاج اعتماد مدير
  DISCOUNT_APPROVAL_INVALID: 'E-DSC-002', // اعتماد الخصم غير صالح أو منتهٍ أو مستخدم
  DISCOUNT_APPROVER_NOT_AUTHORIZED: 'E-DSC-003', // المعتمِد لا يملك صلاحية اعتماد الخصم
  // UI slice (2026-12-10) — the registry was 13 codes behind errors.py, which
  // the API has been returning since waves 1-2 and the mobile round. Append
  // only: nothing above is redefined. Pinned to errors.py by
  // apps/web/src/lib/api-errors.test.ts.
  STOCKTAKE_RECOUNT_REQUIRED: 'E-STK-005', // سطور الجرد تحتاج إعادة عد قبل الاعتماد
  DISCOUNT_LIMIT_EXCEEDED: 'E-POS-001', // الخصم يتجاوز الحد المسموح — يحتاج اعتماد مدير
  DB_UNAVAILABLE: 'E-SYS-002', // قاعدة البيانات لا تستجيب — العملية لم تُسجَّل
  MOB_TOKEN_EXPIRED: 'E-MOB-001', // انتهت جلسة الهاتف
  MOB_PROOF_REJECTED: 'E-MOB-002', // رفض الجهاز إثبات الهاتف
  MOB_DEVICE_NOT_APPROVED: 'E-MOB-003', // الهاتف في انتظار الموافقة
  MOB_DEVICE_REVOKED: 'E-MOB-004', // الهاتف ملغى — أعد الربط
  MOB_NO_ACCESS: 'E-MOB-005', // الحساب غير مسموح له بتطبيق الهاتف
  MOB_BRANCH_REQUIRED: 'E-MOB-006', // اختر الفرع
  MOB_APP_OUTDATED: 'E-MOB-007', // إصدار التطبيق قديم
  MOB_PAIRING_INVALID: 'E-MOB-008', // رمز الربط غير صحيح أو منتهٍ
  MOB_REAPPROVAL_REQUIRED: 'E-MOB-009', // استُعيدت نسخة احتياطية — أعد اعتماد الهاتف
  MOB_REAPPROVAL_CODE_INVALID: 'E-MOB-010', // رمز إعادة الاعتماد غير صالح
  // multi-till: the edge could not be made to match the registry, so nothing
  // was saved (the 409 on the last active till carries this code too)
  TILL_GATEWAY_FAILED: 'E-TIL-001',
} as const;

export type ErrorCode = (typeof ERROR_CODES)[keyof typeof ERROR_CODES];

/** Unified API response shape (CLAUDE.md). */
export interface ApiResponse<T> {
  success: boolean;
  data?: T;
  error?: {
    code: string; // from the registry — the UI translates
    message: string; // request-language fallback text
    details?: unknown; // debugging only — never shown to the user
  };
  meta?: {
    page: number;
    total: number;
    per_page: number;
  };
}

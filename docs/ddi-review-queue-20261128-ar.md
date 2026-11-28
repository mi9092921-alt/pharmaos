# حزمة مراجعة التداخلات الدوائية — 2026-11-28

## النتيجة

تم تجهيز أكبر طابور مراجعة آمن من فهرس الأدلة المحلي:

- **23,300** سجلًا فريدًا pending clinical review.
- المصدر: **23,306** علاقة من `source-relations.jsonl`.
- استُبعدت **6** أزواج موجودة في `approved-interactions.jsonl`.
- لا توجد موافقة آلية، ولا توجد قيمة `severity` أو `clinical_effect` أو `management` مفروضة على سجلات الطابور.
- الحقول الثلاثة `severity` و`clinical_effect` و`management` موجودة صراحةً في **كل** سجل، وقيمتها `null` حتى يملأها الصيدلي من الدليل؛ لا تُستخدم قيمة افتراضية مثل `moderate`.
- كل سجل يحمل `runtime_action: warn_only_no_block` و`clinical_review_status: source_evidence_unreviewed`.

## ترتيب المراجعة

`review_priority` هو ترتيب عمل فقط، وليس شدة سريرية:

| الأولوية |  العدد | قاعدة الترتيب                             |
| -------- | -----: | ----------------------------------------- |
| P0       | 10,467 | لغة تحذيرية عالية العواقب في مقتطف النشرة |
| P1       |  7,475 | لغة قابلة لإجراء سريري مع دليل متكرر      |
| P2       |  3,155 | لغة قابلة لإجراء أو تكرار متوسط للدليل    |
| P3       |  2,203 | ذكر منفرد/غير إجرائي أو يحتاج تنقية هوية  |

وجود سجل في P0 لا يعني أن شدته `high`، ووجوده في P3 لا يعني أن التداخل غير موجود. المراجع الصيدلي هو من يحدد القرار السريري.

وُسم **1,726** سجلًا بــ`standalone_salt_or_ion_token` (مثل `sodium` أو `chloride`) وأُجّلت إلى P3 لتنقية الهوية أولًا؛ لا يجوز اعتمادها كتداخل دوائي بالاسم المجرد.

## الملفات الناتجة

- `outputs/ddi-free-source-20261113/normalized-v0.3.0/ddi/review-queue/source-relations-review-20261128.jsonl`
- `outputs/ddi-free-source-20261113/normalized-v0.3.0/ddi/review-queue/source-relations-review-20261128.json`
- `installer/dist/installer/win-unpacked/resources/ddi/ddi/review-queue/source-relations-review-20261128.jsonl`
- `installer/dist/installer/win-unpacked/resources/ddi/ddi/review-queue/source-relations-review-20261128.json`

هذه الملفات مخرجات محلية مستثناة من Git، بينما مولّدها محفوظ في:

- `tools/prepare_ddi_review_queue.py`
- `tools/validate_ddi_approved_dataset.py`

## إعادة التوليد

```powershell
python tools\prepare_ddi_review_queue.py `
  outputs\ddi-free-source-20261113\normalized-v0.3.0 `
  --output outputs\ddi-free-source-20261113\normalized-v0.3.0\ddi\review-queue\source-relations-review-20261128.jsonl `
  --report outputs\ddi-free-source-20261113\normalized-v0.3.0\ddi\review-queue\source-relations-review-20261128.json
```

## شرط الترقية إلى `CLINICALLY_APPROVED`

لا يجوز نسخ سجل إلى `approved-interactions.jsonl` إلا بعد إكمال ومراجعة:

`pharmacist_reviewer_id`, `reviewed_at`, `severity`, `clinical_effect`, `management`, `source_document_id`, `source_section`, و`source_url`.

كما يجب أن يراجع الصيدلي مقتطف الدليل نفسه؛ فقد يمثل النص تداخلًا حقيقيًا، أو ذكرًا لفئة دوائية، أو فقرة تنفي وجود تداخل مهم سريريًا.

للتحقق من أن ملف الاعتماد لا يحتوي سجلًا ناقصًا:

```powershell
python tools\validate_ddi_approved_dataset.py outputs\ddi-free-source-20261113\normalized-v0.3.0
```

## حزمة runtime وبناء المثبّت

لا تُحفظ حزمة DDI الخام داخل Git. يجب أن يوفّر نظام الإصدار artifact مفكوكًا
في `DDI_DATASET_DIR`، ثم يُشغّل بناء المثبّت. أداة التحضير تتحقق من:

- تطابق `dataset_id` و`dataset_version` مع `installer/ddi-runtime-release.json`.
- أن الحالة `CLINICALLY_APPROVED` وأن هوية المراجع موجودة.
- صحة كل سجل معتمد و`SHA-256` للملفات runtime.
- نسخ الملفات الأربعة اللازمة فقط إلى `installer/dist/ddi`، دون أدلة المراجعة
  أو ملفات الأدلة الخام.

للبناء المحلي:

```powershell
$env:DDI_DATASET_DIR = "D:\path\to\ddi-release"
powershell -ExecutionPolicy Bypass -File installer\build-installer.ps1
```

في CI يجب تنزيل artifact ثابت الإصدار والتحقق من توقيعه أو checksum قبل ضبط
`DDI_DATASET_DIR`. لا ينبغي أن يعتمد البناء على مجلد `outputs` المحلي.

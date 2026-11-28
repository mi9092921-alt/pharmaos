-- 20261128000400_ddi_catalog_reviewed_down.sql
-- يتراجع عن migration 000400: يُزيل ربط الكتالوج ثم يُزيل المكونات.

-- إزالة الربط المُعتمد (تُزيل فقط الربط الصادر عن هذا الـ migration)
DELETE FROM medication_ingredients
WHERE mapping_source = 'ddi_dataset_v0.4.0_manual_review';

-- إزالة المكونات العشرة
DELETE FROM ddi_ingredients
WHERE ingredient_id IN (
    'ing_rxcui_19484',
    'ing_rxcui_435',
    'ing_rxcui_723',
    'ing_rxcui_8698',
    'ing_rxcui_519',
    'ing_rxcui_11289',
    'ing_rxcui_6809',
    'ing_rxcui_38404',
    'ing_rxcui_18631',
    'ing_rxcui_40790'
);

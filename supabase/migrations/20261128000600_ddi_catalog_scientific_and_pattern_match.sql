-- 20261128000600_ddi_catalog_scientific_and_pattern_match.sql
-- يربط الأدوية الموجودة في جدول medications بالمكونات النشطة المعتمدة عبر:
--   1. scientific_name (مثل Bisoprolol, Albuterol, Salbutamol, Metformin, ...)
--   2. trade_name / trade_name_ar بالبادئة (مثل Concor 5, Ventolin Inhaler, كونكور 5, ...)
-- حتى لا تفشل مطابقة الأدوية ذات التركيز أو الشكل الصيدلاني في الاسم التجاري.

INSERT INTO medication_ingredients
    (medication_id, ingredient_id, mapping_status, mapping_source, mapping_confidence)
SELECT DISTINCT
    m.id,
    v.ingredient_id,
    'reviewed',
    'ddi_dataset_v0.4.0_scientific_match',
    1.0
FROM (VALUES
    -- (ingredient_pattern_regex, trade_en_prefix, trade_ar_prefix, ingredient_id)
    ('bisoprolol',               'Concor%',      'كونكور%',      'ing_rxcui_19484'),
    ('albuterol|salbutamol',     'Ventolin%',    'فنتولين%',     'ing_rxcui_435'),
    ('amoxicillin',              'Augmentin%',   'أوجمنتين%',    'ing_rxcui_723'),
    ('probenecid',               'Probenecid%',  'بروبينسيد%',   'ing_rxcui_8698'),
    ('allopurinol',              'Zyloric%',     'زيلوريك%',     'ing_rxcui_519'),
    ('warfarin',                 'Marevan%',     'ماريفان%',     'ing_rxcui_11289'),
    ('metformin',                'Glucophage%',  'جلوكوفاج%',    'ing_rxcui_6809'),
    ('topiramate',               'Topamax%',     'توباماكس%',    'ing_rxcui_38404'),
    ('azithromycin',             'Zithromax%',   'زيثروماكس%',   'ing_rxcui_18631'),
    ('pantoprazole',             'Controloc%',   'كونترولوك%',   'ing_rxcui_40790')
) AS v(sci_regex, trade_en_like, trade_ar_like, ingredient_id)
JOIN ddi_ingredients di
    ON di.ingredient_id = v.ingredient_id
    AND NOT di.is_deleted
JOIN medications m
    ON NOT m.is_deleted
    AND (
        COALESCE(m.scientific_name, '') ~* ('\m(' || v.sci_regex || ')\M')
        OR COALESCE(m.trade_name, '') ~* ('\m(' || v.sci_regex || ')\M')
        OR m.trade_name ILIKE v.trade_en_like
        OR COALESCE(m.trade_name_ar, '') LIKE v.trade_ar_like
    )
ON CONFLICT ON CONSTRAINT uq_medication_ingredient DO NOTHING;

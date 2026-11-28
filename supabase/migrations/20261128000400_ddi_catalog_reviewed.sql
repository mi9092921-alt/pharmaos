-- 20261128000400_ddi_catalog_reviewed.sql
-- يُدرج المكونات النشطة المعتمدة للأزواج السبعة المُراجعة سريريًا ويربطها
-- بالأدوية المصرية في الكتالوج، ويرفع mapping_status إلى 'reviewed'.
--
-- المكونات المدرجة (10 مكونات):
--   bisoprolol (19484), albuterol (435), amoxicillin (723), probenecid (8698),
--   allopurinol (519), warfarin (11289), metformin (6809), topiramate (38404),
--   azithromycin (18631), pantoprazole (40790)
--
-- الربط بالكتالوج المصري (medication_ingredients):
--   Concor      → bisoprolol     | Ventolin → albuterol
--   Augmentin   → amoxicillin    | Glucophage → metformin
--   Topamax     → topiramate     | Zithromax → azithromycin
--   Controloc   → pantoprazole
--   (Warfarin, Allopurinol, Probenecid: تُضاف بمجرد إضافة الكتالوج المصري)

-- ─────────────────────────────────────────────────────────────────────────────
-- 1. إدراج المكونات النشطة
-- ─────────────────────────────────────────────────────────────────────────────
INSERT INTO ddi_ingredients (ingredient_id, rxcui, name, tty, identity_status)
VALUES
    ('ing_rxcui_19484', '19484',  'bisoprolol',    'IN', 'rxnorm_observed'),
    ('ing_rxcui_435',   '435',    'albuterol',      'IN', 'rxnorm_observed'),
    ('ing_rxcui_723',   '723',    'amoxicillin',    'IN', 'rxnorm_observed'),
    ('ing_rxcui_8698',  '8698',   'probenecid',     'IN', 'rxnorm_observed'),
    ('ing_rxcui_519',   '519',    'allopurinol',    'IN', 'rxnorm_observed'),
    ('ing_rxcui_11289', '11289',  'warfarin',       'IN', 'rxnorm_observed'),
    ('ing_rxcui_6809',  '6809',   'metformin',      'IN', 'rxnorm_observed'),
    ('ing_rxcui_38404', '38404',  'topiramate',     'IN', 'rxnorm_observed'),
    ('ing_rxcui_18631', '18631',  'azithromycin',   'IN', 'rxnorm_observed'),
    ('ing_rxcui_40790', '40790',  'pantoprazole',   'IN', 'rxnorm_observed')
ON CONFLICT (ingredient_id) DO UPDATE SET
    rxcui            = EXCLUDED.rxcui,
    name             = EXCLUDED.name,
    tty              = EXCLUDED.tty,
    identity_status  = EXCLUDED.identity_status,
    updated_at       = NOW();

-- ─────────────────────────────────────────────────────────────────────────────
-- 2. ربط كتالوج الأدوية المصرية بالمكونات وإعادة تعيين mapping_status = reviewed
--    استخدام subquery من جدول medications حتى لا يُخزَّن UUID مباشرة في
--    migration (الـ UUID يتغير بين البيئات)
-- ─────────────────────────────────────────────────────────────────────────────
INSERT INTO medication_ingredients
    (medication_id, ingredient_id, mapping_status, mapping_source, mapping_confidence)
SELECT
    m.id,
    v.ingredient_id,
    'reviewed',
    'ddi_dataset_v0.4.0_manual_review',
    1.0
FROM (VALUES
    -- (trade_name_ar,     trade_name_en,   ingredient_id)
    ('كونكور',   'Concor',      'ing_rxcui_19484'),
    ('فنتولين',  'Ventolin',    'ing_rxcui_435'),
    ('أوجمنتين', 'Augmentin',   'ing_rxcui_723'),
    ('جلوكوفاج', 'Glucophage',  'ing_rxcui_6809'),
    ('توباماكس', 'Topamax',     'ing_rxcui_38404'),
    ('زيثروماكس','Zithromax',   'ing_rxcui_18631'),
    ('كونترولوك','Controloc',   'ing_rxcui_40790')
) AS v(name_ar, name_en, ingredient_id)
JOIN medications m
    ON m.trade_name_ar = v.name_ar
    OR m.trade_name ILIKE v.name_en
WHERE NOT m.is_deleted
ON CONFLICT (medication_id, ingredient_id) DO UPDATE SET
    mapping_status     = 'reviewed',
    mapping_source     = EXCLUDED.mapping_source,
    mapping_confidence = EXCLUDED.mapping_confidence,
    updated_at         = NOW();

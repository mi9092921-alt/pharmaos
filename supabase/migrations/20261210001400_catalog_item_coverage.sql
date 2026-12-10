-- ============================================================================
-- WAVE 3 / slice 3 — coverage per product, in the four terms a pharmacist uses.
--
-- 20261210000600 already answers "is this item complete for a purpose" with
-- catalog_item_completeness: four axes, each complete / verified, plus a branch
-- dashboard. That is the right shape for a dashboard and the wrong shape for a
-- shelf: it returns one boolean per axis, so a screen can say "identity: no" and
-- nothing about which of the eight definition fields is the missing one, and it
-- has no notion of "can I sell this today".
--
-- This view answers the shelf question, per product:
--
--   identity    which definition fields are there: the two names, the scientific
--               name, the manufacturer (the licence holder), the classification,
--               the dosage form, the strength and the country
--   ingredient  is an active ingredient recorded at all
--   barcode     is there a REAL barcode: a row in medication_barcodes (what the
--               till scans) or a GTIN on a pack identity. The import stores a
--               placeholder as absence, so a placeholder can never count here
--   price       does a sellable pack carry a price the till would charge
--   packaging   is there a sellable pack at all
--   saleable    a sellable pack with a positive price: the two conditions the POS
--               actually needs, nothing more
--
-- `missing` is the list of stable codes for whatever is absent, so a screen can
-- translate them and a report can count them. Codes are stable identifiers, not
-- sentences: the API layer does not carry Arabic or English prose (CLAUDE.md).
--
-- Presence is not the same as certainty, and this view says both. A field that is
-- filled in from a third-party dataset is present and unverified; the *_verified
-- flags come straight from catalog_item_completeness, so the screen can mark a
-- value as unconfirmed instead of presenting it as checked. Nothing here defaults
-- a missing value to anything: absence is reported as absence.
--
-- The price rule is deliberately the till's own number (medication_packaging.
-- selling_price, which the price-version trigger keeps in step) rather than
-- "somebody verified a price": a product whose price is unverified is still
-- saleable, and saying otherwise would hide 24,949 items behind a review process
-- the pharmacy has not run yet. Verification stays where it already lives, in
-- catalog_item_completeness.
-- ============================================================================

CREATE OR REPLACE VIEW catalog_item_coverage AS
WITH identity_fields AS (
    SELECT
        i.medication_id,
        btrim(COALESCE(i.trade_name_en, '')) <> ''  AS has_trade_name_en,
        btrim(COALESCE(i.trade_name_ar, '')) <> ''  AS has_trade_name_ar,
        btrim(COALESCE(i.scientific_name, '')) <> '' AS has_scientific_name,
        btrim(COALESCE(i.manufacturer, '')) <> ''   AS has_manufacturer,
        btrim(COALESCE(i.classification, '')) <> '' AS has_classification,
        btrim(COALESCE(i.dosage_form, '')) <> ''    AS has_dosage_form,
        btrim(COALESCE(i.strength_text, '')) <> ''  AS has_strength,
        i.country_code IS NOT NULL                  AS has_country_code
    FROM catalog_product_identities i
    WHERE NOT i.is_deleted
), ingredient_state AS (
    SELECT i.medication_id, count(ai.id) AS ingredient_count
    FROM catalog_product_identities i
    JOIN catalog_active_ingredients ai ON ai.identity_id = i.id AND NOT ai.is_deleted
    WHERE NOT i.is_deleted
    GROUP BY i.medication_id
), pack_state AS (
    SELECT mp.medication_id,
           count(*) AS sellable_levels,
           count(*) FILTER (WHERE mp.selling_price > 0) AS priced_levels
    FROM medication_packaging mp
    WHERE NOT mp.is_deleted AND mp.is_sellable
    GROUP BY mp.medication_id
), barcode_state AS (
    SELECT medication_id, count(*) AS barcodes
    FROM (
        SELECT mb.medication_id FROM medication_barcodes mb WHERE NOT mb.is_deleted
        UNION ALL
        SELECT pi.medication_id
        FROM catalog_pack_identities pi
        WHERE NOT pi.is_deleted
          AND (pi.gtin IS NOT NULL OR pi.primary_barcode_id IS NOT NULL)
    ) found
    GROUP BY medication_id
), flags AS (
    SELECT
        m.id AS medication_id,
        m.trade_name,
        m.trade_name_ar,
        COALESCE(f.has_trade_name_en, FALSE)  AS has_trade_name_en,
        COALESCE(f.has_trade_name_ar, FALSE)  AS has_trade_name_ar,
        COALESCE(f.has_scientific_name, FALSE) AS has_scientific_name,
        COALESCE(f.has_manufacturer, FALSE)   AS has_manufacturer,
        COALESCE(f.has_classification, FALSE) AS has_classification,
        COALESCE(f.has_dosage_form, FALSE)    AS has_dosage_form,
        COALESCE(f.has_strength, FALSE)       AS has_strength,
        COALESCE(f.has_country_code, FALSE)   AS has_country_code,
        COALESCE(g.ingredient_count, 0)       AS ingredient_count,
        COALESCE(p.sellable_levels, 0)        AS sellable_levels,
        COALESCE(p.priced_levels, 0)          AS priced_levels,
        COALESCE(b.barcodes, 0)               AS barcodes,
        COALESCE(c.identity_verified, FALSE)  AS identity_verified,
        COALESCE(c.barcode_verified, FALSE)   AS barcode_verified,
        COALESCE(c.price_verified, FALSE)     AS price_verified
    FROM medications m
    LEFT JOIN identity_fields f ON f.medication_id = m.id
    LEFT JOIN ingredient_state g ON g.medication_id = m.id
    LEFT JOIN pack_state p ON p.medication_id = m.id
    LEFT JOIN barcode_state b ON b.medication_id = m.id
    LEFT JOIN catalog_item_completeness c ON c.medication_id = m.id
    WHERE NOT m.is_deleted
)
SELECT
    medication_id,
    trade_name,
    trade_name_ar,
    sellable_levels,
    (
        has_trade_name_en AND has_trade_name_ar AND has_scientific_name
        AND has_manufacturer AND has_classification AND has_dosage_form
        AND has_strength AND has_country_code
    ) AS identity_present,
    (ingredient_count > 0) AS ingredient_present,
    (barcodes > 0)         AS barcode_present,
    (priced_levels > 0)    AS price_present,
    (sellable_levels > 0)  AS packaging_present,
    (sellable_levels > 0 AND priced_levels > 0) AS saleable,
    array_remove(
        ARRAY[
            CASE WHEN NOT has_trade_name_en  THEN 'identity.trade_name_en'  END,
            CASE WHEN NOT has_trade_name_ar  THEN 'identity.trade_name_ar'  END,
            CASE WHEN NOT has_scientific_name THEN 'identity.scientific_name' END,
            CASE WHEN NOT has_manufacturer   THEN 'identity.manufacturer'   END,
            CASE WHEN NOT has_classification THEN 'identity.classification' END,
            CASE WHEN NOT has_dosage_form    THEN 'identity.dosage_form'    END,
            CASE WHEN NOT has_strength       THEN 'identity.strength'       END,
            CASE WHEN NOT has_country_code   THEN 'identity.country_code'   END,
            CASE WHEN ingredient_count = 0   THEN 'ingredient'              END,
            CASE WHEN barcodes = 0           THEN 'barcode'                 END,
            CASE WHEN priced_levels = 0      THEN 'price'                   END,
            CASE WHEN sellable_levels = 0    THEN 'packaging'               END
        ],
        NULL
    ) AS missing,
    identity_verified,
    barcode_verified,
    price_verified
FROM flags;

COMMENT ON VIEW catalog_item_coverage IS
    'Per product: which definition fields, an active ingredient, a real barcode and a '
    'price are present, and whether the item can be sold today (sellable pack + positive '
    'price). `missing` carries stable codes for the gaps so the screen translates them.';

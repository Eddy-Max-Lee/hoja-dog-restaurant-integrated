-- Seed: 米與多蜜東興店 (台北市松山區東興路23號) ended business on
-- 2025-11-25; the brand continues at 南港 LaLaport 6F. Verified from
-- Mirror Media / UDN / ETtoday reports of the official announcement.
-- Run after 001. Idempotent (upsert). To undo, set business_status back
-- to 'open' or delete the row; diary entries themselves are untouched.
INSERT INTO hoja_place_status (
    status_key, display_name, address, business_status, status_source,
    status_checked_at, evidence_url, successor_name, successor_address,
    updated_at)
VALUES (
    '米與多蜜|台北市松山區東興路23號',
    '米與多蜜',
    '台北市松山區東興路23號',
    'permanently_closed',
    'admin_seed',
    now(),
    'https://www.mirrormedia.mg/story/20251113edi041',
    '米與多蜜南港店',
    '台北市南港區經貿二路131號6樓',
    now())
ON CONFLICT (status_key) DO UPDATE SET
    business_status = EXCLUDED.business_status,
    status_source = EXCLUDED.status_source,
    status_checked_at = EXCLUDED.status_checked_at,
    evidence_url = EXCLUDED.evidence_url,
    successor_name = EXCLUDED.successor_name,
    successor_address = EXCLUDED.successor_address,
    updated_at = EXCLUDED.updated_at;

CREATE TABLE IF NOT EXISTS hoja_schema_versions (
    component TEXT PRIMARY KEY,
    version INTEGER NOT NULL,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_places (
    place_id UUID PRIMARY KEY,
    place_type TEXT NOT NULL CHECK (place_type IN ('restaurant','attraction','hotel','unknown')),
    classification_status TEXT NOT NULL DEFAULT 'pending',
    display_name TEXT NOT NULL,
    normalized_name TEXT NOT NULL,
    formatted_address TEXT,
    normalized_address TEXT,
    latitude DOUBLE PRECISION,
    longitude DOUBLE PRECISION,
    phone TEXT,
    website_url TEXT,
    timezone TEXT,
    business_status TEXT,
    canonical_data_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    merged_into_place_id UUID REFERENCES hoja_places(place_id),
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_place_sources (
    source_id UUID PRIMARY KEY,
    place_id UUID NOT NULL REFERENCES hoja_places(place_id),
    provider TEXT NOT NULL,
    provider_place_id TEXT,
    original_url TEXT,
    normalized_url TEXT,
    normalized_source_url_hash TEXT,
    source_author TEXT,
    source_summary TEXT,
    source_payload JSONB,
    fetched_at TIMESTAMPTZ,
    expires_at TIMESTAMPTZ,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE UNIQUE INDEX IF NOT EXISTS hoja_place_sources_url_uq
ON hoja_place_sources(provider, normalized_source_url_hash)
WHERE normalized_source_url_hash IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS hoja_place_sources_provider_id_uq
ON hoja_place_sources(provider, provider_place_id)
WHERE provider_place_id IS NOT NULL AND provider_place_id <> '';

CREATE TABLE IF NOT EXISTS hoja_notebook_places (
    notebook_place_id UUID PRIMARY KEY,
    notebook_id TEXT NOT NULL REFERENCES hoja_notebooks(notebook_id),
    place_id UUID NOT NULL REFERENCES hoja_places(place_id),
    added_by_user_id TEXT,
    user_note TEXT,
    visit_status TEXT,
    sort_order INTEGER,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    UNIQUE (notebook_id, place_id)
);

CREATE TABLE IF NOT EXISTS hoja_notebook_place_sources (
    notebook_place_id UUID NOT NULL REFERENCES hoja_notebook_places(notebook_place_id) ON DELETE CASCADE,
    source_id UUID NOT NULL REFERENCES hoja_place_sources(source_id) ON DELETE CASCADE,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (notebook_place_id, source_id)
);

CREATE TABLE IF NOT EXISTS hoja_place_classifications (
    classification_id BIGSERIAL PRIMARY KEY,
    place_id UUID NOT NULL REFERENCES hoja_places(place_id) ON DELETE CASCADE,
    place_type TEXT NOT NULL CHECK (place_type IN ('restaurant','attraction','hotel','unknown')),
    confidence DOUBLE PRECISION NOT NULL CHECK (confidence >= 0 AND confidence <= 1),
    evidence_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    classification_source TEXT NOT NULL,
    corrected_by_user_id TEXT,
    classifier_version TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_restaurant_details (
    place_id UUID PRIMARY KEY REFERENCES hoja_places(place_id) ON DELETE CASCADE,
    recommended_dishes_json JSONB NOT NULL DEFAULT '[]'::jsonb,
    reservation_url TEXT,
    booking_url TEXT,
    detail_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_hotel_details (
    place_id UUID PRIMARY KEY REFERENCES hoja_places(place_id) ON DELETE CASCADE,
    price_level TEXT,
    price_range_json JSONB,
    parking_options_json JSONB,
    accessibility_options_json JSONB,
    allows_dogs BOOLEAN,
    detail_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_attraction_details (
    place_id UUID PRIMARY KEY REFERENCES hoja_places(place_id) ON DELETE CASCADE,
    price_level TEXT,
    price_range_json JSONB,
    parking_options_json JSONB,
    accessibility_options_json JSONB,
    good_for_children BOOLEAN,
    restroom BOOLEAN,
    detail_json JSONB NOT NULL DEFAULT '{}'::jsonb,
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_place_imports (
    import_id UUID PRIMARY KEY,
    idempotency_key TEXT NOT NULL UNIQUE,
    notebook_id TEXT NOT NULL,
    actor_user_id TEXT NOT NULL,
    source_url_hash TEXT NOT NULL,
    place_id UUID REFERENCES hoja_places(place_id),
    status TEXT NOT NULL,
    duplicate_scope TEXT,
    api_calls_made INTEGER NOT NULL DEFAULT 0,
    error_code TEXT,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_place_merge_audit (
    audit_id BIGSERIAL PRIMARY KEY,
    source_place_id UUID NOT NULL,
    target_place_id UUID NOT NULL,
    action TEXT NOT NULL CHECK (action IN ('merge','split','restore')),
    actor_user_id TEXT,
    snapshot_json JSONB NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS hoja_place_tags (
    notebook_place_id UUID NOT NULL REFERENCES hoja_notebook_places(notebook_place_id) ON DELETE CASCADE,
    tag_name TEXT NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (notebook_place_id, tag_name)
);

CREATE TABLE IF NOT EXISTS hoja_place_provider_cache (
    place_id UUID NOT NULL REFERENCES hoja_places(place_id) ON DELETE CASCADE,
    cache_kind TEXT NOT NULL,
    provider TEXT NOT NULL,
    payload_json JSONB NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL,
    expires_at TIMESTAMPTZ NOT NULL,
    PRIMARY KEY (place_id, cache_kind, provider)
);

CREATE TABLE IF NOT EXISTS hoja_legacy_place_map (
    legacy_table_name TEXT NOT NULL,
    legacy_row_id UUID NOT NULL,
    place_id UUID NOT NULL REFERENCES hoja_places(place_id),
    checksum TEXT NOT NULL,
    migrated_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    PRIMARY KEY (legacy_table_name, legacy_row_id)
);

CREATE INDEX IF NOT EXISTS hoja_place_sources_place_idx ON hoja_place_sources(place_id);
CREATE INDEX IF NOT EXISTS hoja_notebook_places_place_idx ON hoja_notebook_places(place_id);
CREATE INDEX IF NOT EXISTS hoja_classifications_place_idx ON hoja_place_classifications(place_id);

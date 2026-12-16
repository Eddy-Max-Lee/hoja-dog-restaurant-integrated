ALTER TABLE hoja_notebook_places
ADD COLUMN IF NOT EXISTS private_metadata_json JSONB NOT NULL DEFAULT '{}'::jsonb;

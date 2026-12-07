-- Single-outlet menu: one numeric price column expressed in rupees.
-- One product row per size; one add-on row per size-specific surcharge.
-- id is a stable UUIDv5 string derived from sku by the importer.

CREATE TABLE IF NOT EXISTS live_menu (
    id            TEXT PRIMARY KEY NOT NULL CHECK (
        length(id) = 36 AND
        substr(id, 9, 1) = '-' AND substr(id, 14, 1) = '-' AND
        substr(id, 19, 1) = '-' AND substr(id, 24, 1) = '-'
    ),
    row_type      TEXT NOT NULL CHECK (row_type IN ('product', 'addon')),
    sku           TEXT NOT NULL UNIQUE,
    name          TEXT NOT NULL,
    category      TEXT NOT NULL,
    description   TEXT,
    diet          TEXT CHECK (diet IN ('veg', 'nonveg', 'unknown')),
    size          TEXT CHECK (size IN ('Regular', 'Medium', 'Large')),
    price_rupees  NUMERIC CHECK (
        price_rupees IS NULL OR
        (typeof(price_rupees) IN ('integer', 'real') AND price_rupees >= 0)
    ),
    CHECK (row_type <> 'addon' OR size IS NOT NULL)
);

CREATE INDEX IF NOT EXISTS idx_live_menu_catalog
    ON live_menu(row_type, category, name, size);

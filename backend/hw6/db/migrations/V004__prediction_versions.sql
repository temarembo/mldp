-- Separate model-input revision from cache generation (task status also changes cache).
CREATE SEQUENCE cache_generation_seq;
CREATE TABLE item_versions (
    item_id INTEGER PRIMARY KEY,
    revision BIGINT NOT NULL DEFAULT 0,
    cache_generation BIGINT NOT NULL DEFAULT 0
);
INSERT INTO item_versions(item_id) SELECT id FROM items;
INSERT INTO item_versions(item_id) SELECT DISTINCT item_id FROM prediction_results ON CONFLICT DO NOTHING;

ALTER TABLE items ADD COLUMN is_closed BOOLEAN NOT NULL DEFAULT FALSE;

-- /predict may evaluate an ID not stored in items; preserve that API contract.
-- Separate sources prevent full-payload requests from poisoning item-based results.
CREATE TABLE prediction_results (
    item_id INTEGER NOT NULL CHECK (item_id > 0),
    source TEXT NOT NULL CHECK (source IN ('item', 'payload')),
    fingerprint TEXT NOT NULL,
    is_allowed BOOLEAN NOT NULL,
    created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (item_id, source)
);
CREATE INDEX moderation_results_item_id_idx ON moderation_results (item_id);

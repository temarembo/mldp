ALTER TABLE items RENAME TO advertisements;
ALTER INDEX items_seller_id_idx RENAME TO advertisements_seller_id_idx;
CREATE INDEX outbox_published_idx ON outbox (published_at) WHERE published_at IS NOT NULL;
CREATE INDEX processed_events_age_idx ON processed_events (processed_at);

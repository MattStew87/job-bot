ALTER TABLE model_attempts ADD COLUMN item_count INTEGER
    CHECK (item_count IS NULL OR (typeof(item_count) = 'integer' AND item_count BETWEEN 1 AND 4));
ALTER TABLE model_attempts ADD COLUMN usage_measured INTEGER CHECK (usage_measured IN (0, 1));

CREATE VIEW model_attempt_costs AS
    SELECT model_attempts.*,
        CASE
            WHEN ended IS NULL THEN 'pending'
            WHEN estimated_microusd IS NOT NULL THEN 'estimated'
            WHEN usage_measured = 0 OR discard_reason = 'usage_unknown'
                OR input_tokens IS NULL OR output_tokens IS NULL
                OR COALESCE(cached_input_tokens, 0) + COALESCE(cache_write_tokens, 0) > input_tokens
                THEN 'missing_usage'
            ELSE 'unknown_price'
        END AS cost_status
    FROM model_attempts;

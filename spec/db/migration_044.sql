-- Migration 044 — partner on-duty intent (advance/escalated dispatch union support)
-- Chains after 043. Idempotent.

ALTER TABLE pujaris ADD COLUMN IF NOT EXISTS duty_on BOOLEAN NOT NULL DEFAULT false;
ALTER TABLE pujaris ADD COLUMN IF NOT EXISTS duty_last_seen_at TIMESTAMPTZ;

INSERT INTO platform_settings (key, value_json) VALUES
    ('advance_duty_stale_hours', '6'::jsonb),
    ('advance_duty_union_enabled', 'false'::jsonb)
ON CONFLICT (key) DO NOTHING;

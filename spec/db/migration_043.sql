-- Migration 043 — launch dispatch posture (min booking lead, urgency/RM/reconfirm defaults)
-- Chains after 042. Idempotent; only bumps values still at seed defaults.

INSERT INTO platform_settings (key, value_json) VALUES
    ('min_booking_lead_hours', '12'::jsonb)
ON CONFLICT (key) DO NOTHING;

UPDATE platform_settings
SET value_json = '6'::jsonb,
    updated_at = now()
WHERE key = 'urgency_escalation_lead_hours'
  AND value_json = '4'::jsonb;

UPDATE platform_settings
SET value_json = '6'::jsonb,
    updated_at = now()
WHERE key = 'rm_escalation_t24_hours'
  AND value_json = '24'::jsonb;

UPDATE platform_settings
SET value_json = '8'::jsonb,
    updated_at = now()
WHERE key = 'reconfirm_lead_hours'
  AND value_json = '24'::jsonb;

UPDATE platform_settings
SET value_json = '8'::jsonb,
    updated_at = now()
WHERE key = 'reconfirm_ping_hours_before_slot'
  AND value_json = '24'::jsonb;
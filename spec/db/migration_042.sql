-- Migration 042 — bookings.completed_at (partner dashboard / earnings buckets)
-- Chains after 041. Idempotent.

ALTER TABLE bookings
    ADD COLUMN IF NOT EXISTS completed_at TIMESTAMPTZ;

UPDATE bookings b
SET completed_at = sub.min_at
FROM (
    SELECT h.booking_id, MIN(h.changed_at) AS min_at
    FROM booking_status_history h
    JOIN status_types st ON st.id = h.status_id
      AND st.domain = 'booking' AND st.code = 'completed'
    GROUP BY h.booking_id
) sub
WHERE b.id = sub.booking_id
  AND b.completed_at IS NULL;

CREATE INDEX IF NOT EXISTS ix_bookings_pujari_completed_at
    ON bookings (pujari_id, completed_at)
    WHERE completed_at IS NOT NULL;

CREATE OR REPLACE FUNCTION trg_bookings_set_completed_at() RETURNS TRIGGER AS $$
DECLARE
    v_completed_id SMALLINT;
BEGIN
    IF NEW.status_id IS NOT DISTINCT FROM OLD.status_id THEN
        RETURN NEW;
    END IF;
    SELECT id INTO v_completed_id FROM status_types
    WHERE domain = 'booking' AND code = 'completed'
    LIMIT 1;
    IF v_completed_id IS NULL THEN
        RETURN NEW;
    END IF;
    IF NEW.status_id = v_completed_id AND NEW.completed_at IS NULL THEN
        NEW.completed_at := now();
    END IF;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS bu_bookings_set_completed_at ON bookings;
CREATE TRIGGER bu_bookings_set_completed_at
    BEFORE UPDATE ON bookings
    FOR EACH ROW EXECUTE FUNCTION trg_bookings_set_completed_at();
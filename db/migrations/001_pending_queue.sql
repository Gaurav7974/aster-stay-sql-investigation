-- Existing installations only. Fresh schemas already include this key.
CREATE INDEX idx_reservations_pending_queue
    ON reservations (status, created_at, id);

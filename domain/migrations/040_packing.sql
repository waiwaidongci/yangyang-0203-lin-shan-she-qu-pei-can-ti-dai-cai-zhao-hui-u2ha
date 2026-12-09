CREATE TABLE reservation(
    reference TEXT PRIMARY KEY,
    slot TEXT NOT NULL REFERENCES meal_slot(code),
    slot_version INTEGER NOT NULL CHECK(slot_version>0),
    original TEXT NOT NULL REFERENCES dish(code),
    batch TEXT NOT NULL REFERENCES batch(id),
    declaration INTEGER NOT NULL CHECK(declaration>0),
    portions INTEGER NOT NULL CHECK(portions>0),
    created INTEGER NOT NULL CHECK(created>=0),
    state TEXT NOT NULL DEFAULT 'held' CHECK(state IN ('held','packed','released')),
    packed_by TEXT,
    packed_at INTEGER,
    CHECK(state<>'packed' OR (packed_by IS NOT NULL AND packed_at>=created))
);
CREATE UNIQUE INDEX one_meal_replacement
    ON reservation(slot) WHERE state IN ('held','packed');
CREATE INDEX reservation_by_batch ON reservation(batch,state);
CREATE VIEW active_packing AS
    SELECT reference,slot,batch,portions,created
    FROM reservation
    WHERE state='held';
CREATE TRIGGER stop_packed_release
BEFORE UPDATE OF state ON reservation
WHEN OLD.state='packed' AND NEW.state<>OLD.state
BEGIN
    SELECT RAISE(ABORT,'Packed receipt is final');
END;

-- 凭原单换批：同一预留单（reference）在停售等晚到事件后改绑新批次。
-- 每次成功换批追加一行；重试由 reservation 当前绑定与本表序号保证不重复扣份。
CREATE TABLE reservation_swap(
    reference TEXT NOT NULL REFERENCES reservation(reference),
    seq INTEGER NOT NULL CHECK(seq>0),
    from_batch TEXT NOT NULL REFERENCES batch(id),
    to_batch TEXT NOT NULL REFERENCES batch(id),
    portions INTEGER NOT NULL CHECK(portions>0),
    at INTEGER NOT NULL CHECK(at>=0),
    notice TEXT,
    idempotent INTEGER NOT NULL DEFAULT 0 CHECK(idempotent IN (0,1)),
    PRIMARY KEY(reference,seq)
);
CREATE INDEX reservation_swap_batch ON reservation_swap(to_batch);
CREATE INDEX reservation_swap_from ON reservation_swap(from_batch);

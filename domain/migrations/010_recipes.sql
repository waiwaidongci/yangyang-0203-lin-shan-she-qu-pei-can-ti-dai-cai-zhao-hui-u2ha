CREATE TABLE dish(
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    family TEXT NOT NULL,
    texture TEXT NOT NULL CHECK(texture IN ('regular','soft','pureed')),
    transport TEXT NOT NULL CHECK(transport IN ('hot','cold'))
);
CREATE TABLE dish_label(
    dish TEXT NOT NULL REFERENCES dish(code),
    label TEXT NOT NULL,
    PRIMARY KEY(dish,label)
);
CREATE TABLE batch(
    id TEXT PRIMARY KEY,
    dish TEXT NOT NULL REFERENCES dish(code),
    ready INTEGER NOT NULL,
    expires INTEGER NOT NULL CHECK(expires>ready),
    initial INTEGER NOT NULL CHECK(initial>0),
    available INTEGER NOT NULL CHECK(available BETWEEN 0 AND initial),
    supplier TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0)
);
CREATE TABLE waste_entry(
    batch TEXT REFERENCES batch(id),
    version INTEGER NOT NULL CHECK(version>1),
    removed INTEGER NOT NULL CHECK(removed>=0),
    reason TEXT NOT NULL,
    PRIMARY KEY(batch,version)
);
CREATE INDEX dishes_by_family ON dish(family,texture);
CREATE INDEX batches_by_dish_and_expiry ON batch(dish,expires,id);
CREATE INDEX dishes_by_label ON dish_label(label,dish);

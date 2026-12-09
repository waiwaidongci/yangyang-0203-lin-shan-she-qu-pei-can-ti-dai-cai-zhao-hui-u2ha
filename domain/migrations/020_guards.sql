CREATE TABLE declaration(
    dish TEXT NOT NULL REFERENCES dish(code),
    epoch INTEGER NOT NULL CHECK(epoch>0),
    laboratory TEXT NOT NULL,
    quality TEXT NOT NULL CHECK(quality IN ('verified','inconclusive')),
    proof TEXT NOT NULL,
    PRIMARY KEY(dish,epoch),
    UNIQUE(dish,proof)
);
CREATE TABLE ingredient(
    dish TEXT NOT NULL,
    epoch INTEGER NOT NULL,
    allergen TEXT NOT NULL,
    PRIMARY KEY(dish,epoch,allergen),
    FOREIGN KEY(dish,epoch) REFERENCES declaration(dish,epoch)
);
CREATE TABLE slot_allergen(
    slot TEXT NOT NULL REFERENCES meal_slot(code),
    allergen TEXT NOT NULL,
    PRIMARY KEY(slot,allergen)
);
CREATE TABLE diet_revision(
    slot TEXT NOT NULL REFERENCES meal_slot(code),
    version INTEGER NOT NULL CHECK(version>1),
    dietitian TEXT NOT NULL,
    PRIMARY KEY(slot,version)
);
CREATE TABLE sales_stop(
    batch TEXT PRIMARY KEY REFERENCES batch(id),
    notice TEXT NOT NULL UNIQUE,
    reason TEXT NOT NULL
);
CREATE INDEX ingredient_index ON ingredient(allergen,dish,epoch);

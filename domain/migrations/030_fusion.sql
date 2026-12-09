CREATE TABLE substitute(
    from_dish TEXT NOT NULL REFERENCES dish(code),
    to_dish TEXT NOT NULL REFERENCES dish(code),
    priority INTEGER NOT NULL CHECK(priority BETWEEN 1 AND 100),
    chef TEXT NOT NULL,
    active INTEGER NOT NULL CHECK(active IN (0,1)),
    CHECK(from_dish<>to_dish),
    PRIMARY KEY(from_dish,to_dish)
);
CREATE INDEX substitute_priority ON substitute(from_dish,active,priority DESC);
CREATE INDEX same_service_menu ON dish(texture,transport,family,code);
CREATE INDEX available_ingredients ON batch(dish,ready,expires) WHERE available>0;
CREATE VIEW active_substitute AS
    SELECT edge.from_dish,d.code,d.name,edge.priority,edge.chef
    FROM substitute edge JOIN dish d ON d.code=edge.to_dish
    WHERE edge.active=1;

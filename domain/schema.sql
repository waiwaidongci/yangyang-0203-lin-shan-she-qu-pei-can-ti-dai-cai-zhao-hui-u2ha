CREATE TABLE delivery_route(
    code TEXT PRIMARY KEY,
    district TEXT NOT NULL,
    transport TEXT NOT NULL CHECK(transport IN ('hot','cold'))
);
CREATE TABLE meal_slot(
    code TEXT PRIMARY KEY,
    route TEXT NOT NULL REFERENCES delivery_route(code),
    meal_at INTEGER NOT NULL CHECK(meal_at>0),
    cutoff INTEGER NOT NULL CHECK(cutoff>=0 AND cutoff<meal_at),
    texture TEXT NOT NULL CHECK(texture IN ('regular','soft','pureed')),
    seniors INTEGER NOT NULL CHECK(seniors BETWEEN 1 AND 50),
    version INTEGER NOT NULL DEFAULT 1 CHECK(version>0)
);
CREATE INDEX slots_by_route_and_time
    ON meal_slot(route,meal_at,code);
CREATE VIEW packing_by_district AS
    SELECT route.district,s.meal_at,s.texture,sum(s.seniors) AS servings
    FROM meal_slot s JOIN delivery_route route ON route.code=s.route
    GROUP BY route.district,s.meal_at,s.texture;
CREATE INDEX routes_by_transport
    ON delivery_route(transport,district);

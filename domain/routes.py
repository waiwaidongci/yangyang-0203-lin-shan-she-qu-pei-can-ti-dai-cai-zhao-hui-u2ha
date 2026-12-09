"""Delivery routes and meal slots for the community kitchen."""
from runtime.errors import BusinessError

def string(body,name,limit=90):
    value=body.get(name)
    if not isinstance(value,str) or not value.strip() or len(value.strip())>limit:
        raise BusinessError(f"Invalid {name}",400,code="invalid_field")
    return value.strip()

def integer(body,name,lower=0,upper=1_000_000):
    value=body.get(name)
    if type(value) is not int or not lower<=value<=upper:
        raise BusinessError(f"Invalid {name}",400,code="invalid_field")
    return value

def route(conn,key):
    row=conn.execute("SELECT * FROM delivery_route WHERE code=?",(key,)).fetchone()
    if row is None:
        raise BusinessError("Unknown delivery route",404,code="unknown_route")
    return row

def slot(conn,key):
    row=conn.execute("SELECT * FROM meal_slot WHERE code=?",(key,)).fetchone()
    if row is None:
        raise BusinessError("Unknown meal slot",404,code="unknown_slot")
    return row

def add_route(conn,body,role):
    key=string(body,"route")
    shipment=string(body,"transport")
    if shipment not in {"hot","cold"}:
        raise BusinessError("Transport must be heated or chilled",422,code="bad_transport")
    conn.execute("INSERT INTO delivery_route(code,district,transport) VALUES (?,?,?)",
                 (key,string(body,"district"),shipment))
    return dict(route(conn,key))

def add_slot(conn,body,role):
    assigned=route(conn,string(body,"route"))
    when=integer(body,"meal_at",1)
    cutoff=integer(body,"cutoff")
    if cutoff>=when:
        raise BusinessError("Dispatch must close before handoff",422,code="cutoff_after_service")
    key=string(body,"slot")
    texture=string(body,"texture")
    if texture not in {"regular","soft","pureed"}:
        raise BusinessError("Unknown texture protocol",422,code="unknown_texture")
    conn.execute(
        """
        INSERT INTO meal_slot(code,route,meal_at,cutoff,texture,seniors)
        VALUES (?,?,?,?,?,?)
        """,
        (key,assigned["code"],when,cutoff,texture,integer(body,"servings",1,50)),
    )
    return dict(slot(conn,key))

def move_cutoff(conn,body,role):
    row=slot(conn,string(body,"slot"))
    cutoff=integer(body,"cutoff")
    matching=integer(body,"version",1)
    if row["version"]!=matching:
        raise BusinessError("Meal slot version changed",code="slot_changed")
    if cutoff>=row["meal_at"]:
        raise BusinessError("Dispatch must close before handoff",422,code="cutoff_after_service")
    if cutoff<=integer(body,"at"):
        raise BusinessError("Replacement decisions cannot already be due",422,code="past_cutoff")
    conn.execute("UPDATE meal_slot SET cutoff=?,version=version+1 WHERE code=?",(cutoff,row["code"]))
    return dict(slot(conn,row["code"]))

def check_clock(row,when):
    if when>=row["cutoff"]:
        raise BusinessError("Packing deadline has passed",409,code="packing_closed")

def list_route(conn,body,role):
    service=route(conn,string(body,"route"))
    start=integer(body,"from")
    end=integer(body,"until",start+1)
    rows=conn.execute(
        """
        SELECT code,meal_at,cutoff,texture,seniors,version
        FROM meal_slot WHERE route=? AND meal_at>=? AND meal_at<? ORDER BY meal_at,code
        """,
        (service["code"],start,end),
    )
    return {"route":dict(service),"slots":[dict(row) for row in rows]}

def transport_for(conn,meal):
    return route(conn,meal["route"])["transport"]


def packing_load(conn,body,role):
    service=route(conn,string(body,"route"))
    at=integer(body,"at")
    limit=integer(body,"through",at+1)
    rows=conn.execute(
        """
        SELECT s.code,s.seniors,s.cutoff,s.meal_at,s.version,r.reference
        FROM meal_slot s
        LEFT JOIN reservation r ON r.slot=s.code AND r.state IN ('held','packed')
        WHERE s.route=? AND s.cutoff>? AND s.cutoff<=?
        ORDER BY s.cutoff,s.code
        """,
        (service["code"],at,limit),
    ).fetchall()
    return {"route":service["code"],"expected":sum(x["seniors"] for x in rows),
            "unclaimed":sum(x["seniors"] for x in rows if x["reference"] is None),
            "slots":[dict(x) for x in rows]}


def current_slot(conn,body,role):
    item=slot(conn,string(body,"slot"))
    when=integer(body,"at")
    return {**dict(item),"temperature_class":transport_for(conn,item),
            "minutes_left":max(0,item["cutoff"]-when),"closed":when>=item["cutoff"]}

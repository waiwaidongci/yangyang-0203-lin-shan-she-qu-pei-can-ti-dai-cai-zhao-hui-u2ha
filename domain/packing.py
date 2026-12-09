"""Reserve an eligible batch atomically and recheck it at handoff."""
from domain import fusion,guards,recipes,routes
from runtime.errors import BusinessError

def receipt(conn,key):
    value=conn.execute("SELECT * FROM reservation WHERE reference=?",(key,)).fetchone()
    if value is None:
        raise BusinessError("Unknown replacement receipt",404,code="unknown_reservation")
    return value

def reserve(conn,body,role):
    reference=routes.string(body,"reference")
    original=routes.string(body,"dish")
    slot_id=routes.string(body,"slot")
    meal=routes.slot(conn,slot_id)
    when=routes.integer(body,"at")
    routes.check_clock(meal,when)
    batch_id=routes.string(body,"batch")
    if meal["version"]!=routes.integer(body,"slot_version",1):
        raise BusinessError("Meal changed since recall",code="slot_changed")
    lot=recipes.batch(conn,batch_id)
    if lot["version"]!=routes.integer(body,"batch_version",1):
        raise BusinessError("Stock changed since recall",code="batch_changed")
    failure,attested=guards.check(conn,meal,lot,when)
    if failure:
        raise BusinessError("Packing gate rejected the candidate",code=failure)
    if attested!=routes.integer(body,"declaration",1):
        raise BusinessError("Recipe changed since recall",code="declaration_changed")
    original_row=recipes.require(conn,original)
    candidates,_,_=fusion.aggregate(fusion.channel_ids(conn,original_row,meal))
    if lot["dish"] not in candidates:
        raise BusinessError("Batch is not a valid replacement for original dish",code="not_recalled")
    count=meal["seniors"]
    updated=conn.execute(
        "UPDATE batch SET available=available-?,version=version+1 WHERE id=? AND available>=?",
        (count,batch_id,count),
    )
    if updated.rowcount!=1:
        raise BusinessError("Insufficient available servings",code="short_inventory")
    conn.execute(
        """
        INSERT INTO reservation(reference,slot,slot_version,original,batch,declaration,portions,created)
        VALUES (?,?,?,?,?,?,?,?)
        """,
        (reference,meal["code"],meal["version"],original,batch_id,attested,count,when),
    )
    return dict(receipt(conn,reference))

def verify(conn,body,role):
    found=receipt(conn,routes.string(body,"reference"))
    meal=routes.slot(conn,found["slot"])
    lot=recipes.batch(conn,found["batch"])
    at=routes.integer(body,"at")
    if found["state"]!="held":
        return {"receipt":dict(found),"condition":found["state"]}
    reason,revision=guards.check(conn,meal,lot,at)
    if not reason and revision!=found["declaration"]:
        reason="declaration_changed"
    if not reason and meal["version"]!=found["slot_version"]:
        reason="slot_changed"
    return {"receipt":dict(found),"condition":reason or "ready_to_pack"}

def release(conn,body,role):
    reservation=receipt(conn,routes.string(body,"reference"))
    if reservation["state"]!="held":
        raise BusinessError("Only a held receipt may be released",code="reservation_closed")
    conn.execute("UPDATE reservation SET state='released' WHERE reference=?",(reservation["reference"],))
    conn.execute("UPDATE batch SET available=available+?,version=version+1 WHERE id=?",
                 (reservation["portions"],reservation["batch"]))
    return dict(receipt(conn,reservation["reference"]))

def fulfill(conn,body,role):
    inspection=verify(conn,body,role)
    reservation=inspection["receipt"]
    if inspection["condition"]!="ready_to_pack":
        raise BusinessError("Reservation must be verified again",code=inspection["condition"])
    when=routes.integer(body,"at")
    meal=routes.slot(conn,reservation["slot"])
    routes.check_clock(meal,when)
    lot=recipes.batch(conn,reservation["batch"])
    if lot["ready"]>when:
        raise BusinessError("Batch is yet to be prepared",409,code="batch_not_ready")
    conn.execute("UPDATE reservation SET state='packed',packed_by=?,packed_at=? WHERE reference=?",
                 (routes.string(body,"chef"),when,reservation["reference"]))
    return dict(receipt(conn,reservation["reference"]))

def open_receipts(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    at=routes.integer(body,"at")
    rows=conn.execute("SELECT reference FROM reservation WHERE slot=? AND state='held' ORDER BY reference",
                      (meal["code"],)).fetchall()
    return {"slot":meal["code"],"pending":[verify(conn,{"reference":row["reference"],"at":at},role) for row in rows]}


def batch_dispatch_report(conn,body,role):
    lot=recipes.batch(conn,routes.string(body,"batch"))
    rows=conn.execute(
        "SELECT reference,state,portions FROM reservation WHERE batch=? ORDER BY created,reference",
        (lot["id"],),
    ).fetchall()
    states={"held":0,"packed":0,"released":0}
    for row in rows:
        states[row["state"]]+=row["portions"]
    stop=guards.stop_order(conn,{"batch":lot["id"]},role)
    return {"batch":lot["id"],"available":lot["available"],"portions":states,
            "sale_stop":stop["stop"],"receipts":[dict(row) for row in rows]}

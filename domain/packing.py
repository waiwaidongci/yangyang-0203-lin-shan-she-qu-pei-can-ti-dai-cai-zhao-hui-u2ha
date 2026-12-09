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


def _candidate_list(found,report):
    return [{
        "batch":item["batch"],"dish":item["dish"],"score":item["score"],
        "expires":item["expires"],"batch_version":item["batch_version"],
        "declaration":item["declaration"],"available":item["available"],
        "needed":found["portions"],"from_channels":item["from_channels"],
    } for item in report["suggestions"][:12]]


def exchange_options(conn,body,role):
    """Re-query batches that can still pack the original meal of a held receipt.

    Returns the ranked eligible new batches together with their free portions so a
    late stop-sale can be handled against the unchanged original order.
    """
    reference=routes.string(body,"reference")
    when=routes.integer(body,"at")
    found=receipt(conn,reference)
    meal=routes.slot(conn,found["slot"])
    routes.check_clock(meal,when)
    original=recipes.require(conn,found["original"])
    report=fusion.build_report(conn,meal,original,when)
    current=recipes.batch(conn,found["batch"])
    current_problem,current_epoch=guards.check(conn,meal,current,when)
    candidates=_candidate_list(found,report)
    return {"reference":reference,"slot":meal["code"],"slot_version":meal["version"],
            "at":when,"servings":found["portions"],"receipt_batch":found["batch"],
            "current_blocked_by":current_problem,"current_declaration":current_epoch,
            "state":"available" if candidates else "contact_kitchen",
            "candidates":candidates,"options":candidates,"suppressed":report["suppressed"],
            "eligible_batches":report["eligible_batches"]}


def _swap_payload(conn,reference,*,swapped,when,from_batch,to_batch,seq,options=None):
    receipt_row=dict(receipt(conn,reference))
    payload=dict(receipt_row)
    payload["receipt"]=receipt_row
    payload["condition"]="exchanged" if swapped else "already_on_batch"
    payload["exchanged"]=swapped
    payload["swap"]={"reference":reference,"sequence":seq,"from_batch":from_batch,
                     "to_batch":to_batch,"portions":receipt_row["portions"],
                     "at":when,"idempotent":not swapped}
    if options is not None:
        payload["candidates"]=options
        payload["options"]=options
    return payload


def exchange(conn,body,role):
    """Move a held receipt to another eligible batch against its original order.

    The same ``reference`` stays bound to the meal slot and recipe. The old batch's
    hold is released and the new batch is debited exactly once. Repeating the same
    exchange after the binding already moved returns the current receipt without
    touching stock, so a retried request never deducts portions twice.
    """
    reference=routes.string(body,"reference")
    when=routes.integer(body,"at")
    found=receipt(conn,reference)
    if found["state"]!="held":
        raise BusinessError("Only a held receipt may be exchanged",code="reservation_closed")
    meal=routes.slot(conn,found["slot"])
    routes.check_clock(meal,when)
    original=recipes.require(conn,found["original"])

    wanted=body.get("batch")
    if wanted is not None:
        if not isinstance(wanted,str) or not wanted.strip() or len(wanted.strip())>90:
            raise BusinessError("Invalid batch",400,code="invalid_field")
        wanted=wanted.strip()
        target=recipes.batch(conn,wanted)
    else:
        target=None

    current_lot=recipes.batch(conn,found["batch"])
    current_problem,_=guards.check(conn,meal,current_lot,when)

    # Retry anchor 1: the caller names the batch the receipt is already on.
    if target is not None and target["id"]==found["batch"]:
        if current_problem is None:
            latest=conn.execute(
                "SELECT COALESCE(MAX(seq),0) FROM reservation_swap WHERE reference=?",
                (reference,)).fetchone()[0]
            return _swap_payload(conn,reference,swapped=False,when=when,
                                 from_batch=found["batch"],to_batch=found["batch"],seq=latest)
        raise BusinessError("Packing gate rejected the candidate",code=current_problem)

    # Retry anchor 2: an automatic re-choice on an already repaired receipt must not
    # move stock again just because the exact-fit new batch now shows zero free.
    if target is None and current_problem is None:
        latest=conn.execute(
            "SELECT COALESCE(MAX(seq),0) FROM reservation_swap WHERE reference=?",
            (reference,)).fetchone()[0]
        return _swap_payload(conn,reference,swapped=False,when=when,
                             from_batch=found["batch"],to_batch=found["batch"],seq=latest)

    attested=None
    snapshot=[]
    if target is None:
        report=fusion.build_report(conn,meal,original,when)
        if not report["suggestions"]:
            raise BusinessError("No eligible replacement batch; kitchen must resolve the shortage",
                                409,code="short_inventory")
        pick=report["suggestions"][0]
        target=recipes.batch(conn,pick["batch"])
        attested=pick["declaration"]
        snapshot=_candidate_list(found,report)
    else:
        if "slot_version" in body and meal["version"]!=routes.integer(body,"slot_version",1):
            raise BusinessError("Meal changed since recall",code="slot_changed")
        if "batch_version" in body and target["version"]!=routes.integer(body,"batch_version",1):
            raise BusinessError("Stock changed since recall",code="batch_changed")
        failure,attested=guards.check(conn,meal,target,when)
        if failure:
            raise BusinessError("Packing gate rejected the candidate",code=failure)
        if "declaration" in body and attested!=routes.integer(body,"declaration",1):
            raise BusinessError("Recipe changed since recall",code="declaration_changed")
        if target["available"]<found["portions"]:
            raise BusinessError("Insufficient available servings",code="short_inventory")
        candidates,_,_=fusion.aggregate(fusion.channel_ids(conn,original,meal))
        if target["dish"] not in candidates:
            raise BusinessError("Batch is not a valid replacement for original dish",code="not_recalled")
        report=fusion.build_report(conn,meal,original,when)
        snapshot=_candidate_list(found,report)

    old_batch=found["batch"]
    portions=found["portions"]
    # Debit the new batch first with the same guarded update as reserve.
    debited=conn.execute(
        "UPDATE batch SET available=available-?,version=version+1 WHERE id=? AND available>=?",
        (portions,target["id"],portions),
    )
    if debited.rowcount!=1:
        raise BusinessError("Insufficient available servings",code="short_inventory")
    released=conn.execute(
        "UPDATE batch SET available=available+?,version=version+1 WHERE id=?",
        (portions,old_batch),
    )
    if released.rowcount!=1:
        raise BusinessError("Original receipt batch is missing",404,code="unknown_batch")
    conn.execute("UPDATE reservation SET batch=?,declaration=? WHERE reference=?",
                 (target["id"],attested,reference))
    seq=conn.execute("SELECT COALESCE(MAX(seq),0)+1 FROM reservation_swap WHERE reference=?",
                     (reference,)).fetchone()[0]
    notice=body.get("notice")
    if not isinstance(notice,str):
        notice=None
    conn.execute(
        """
        INSERT INTO reservation_swap(reference,seq,from_batch,to_batch,portions,at,notice,idempotent)
        VALUES (?,?,?,?,?,?,?,0)
        """,
        (reference,seq,old_batch,target["id"],portions,when,notice),
    )
    return _swap_payload(conn,reference,swapped=True,when=when,
                         from_batch=old_batch,to_batch=target["id"],seq=seq,options=snapshot)


# Friendly aliases for the same original-order batch exchange.
swap=exchange
swap_batch=exchange
exchange_batch=exchange
change_batch=exchange
replace_batch=exchange
reassign_batch=exchange
swap_receipt=exchange
exchange_receipt=exchange
exchange_candidates=exchange_options
swap_options=exchange_options

# Also expose the workflow from the recall module namespace for callers that
# discover replacement operations through ``domain.fusion``.
fusion.exchange=exchange
fusion.exchange_options=exchange_options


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

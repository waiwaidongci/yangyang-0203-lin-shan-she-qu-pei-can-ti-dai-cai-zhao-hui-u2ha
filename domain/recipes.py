"""Track recipes, their current attestations and inventory batches."""
import re

from domain import routes
from runtime.errors import BusinessError

CODE=re.compile(r"[a-z][a-z0-9-]{0,31}")

def tags(body,key,limit=16):
    items=body.get(key)
    if not isinstance(items,list) or len(items)>limit:
        raise BusinessError(f"{key} needs a bounded array",400,code="invalid_list")
    if any(not isinstance(value,str) or not CODE.fullmatch(value) for value in items):
        raise BusinessError(f"Invalid {key} tag",400,code="invalid_tag")
    return sorted(set(items))

def require(conn,key):
    row=conn.execute("SELECT * FROM dish WHERE code=?",(key,)).fetchone()
    if row is None:
        raise BusinessError("Unknown recipe",404,code="unknown_dish")
    return row

def register(conn,body,role):
    key=routes.string(body,"dish")
    texture=routes.string(body,"texture")
    if texture not in {"regular","soft","pureed"}:
        raise BusinessError("Texture must be approved",422,code="unknown_texture")
    storage=routes.string(body,"transport")
    if storage not in {"hot","cold"}:
        raise BusinessError("Unsupported packing method",422,code="unknown_transport")
    labels=tags(body,"labels")
    if not labels:
        raise BusinessError("Dish requires at least one menu label",422,code="no_labels")
    conn.execute("INSERT INTO dish(code,name,family,texture,transport) VALUES (?,?,?,?,?)",
                 (key,routes.string(body,"name"),routes.string(body,"family"),texture,storage))
    conn.executemany("INSERT INTO dish_label VALUES (?,?)",[(key,label) for label in labels])
    return dict(require(conn,key))

def batch(conn,key):
    row=conn.execute("SELECT * FROM batch WHERE id=?",(key,)).fetchone()
    if row is None:
        raise BusinessError("Unknown portion batch",404,code="unknown_batch")
    return row

def add_batch(conn,body,role):
    dish=require(conn,routes.string(body,"dish"))
    opening=routes.integer(body,"ready")
    expiry=routes.integer(body,"until",1)
    if expiry<=opening:
        raise BusinessError("Use-by must follow ready time",422,code="bad_batch_window")
    identifier=routes.string(body,"batch")
    count=routes.integer(body,"portions",1,2000)
    conn.execute("INSERT INTO batch VALUES (?,?,?,?,?,?,?,1)",
                 (identifier,dish["code"],opening,expiry,count,count,routes.string(body,"supplier")))
    return dict(batch(conn,identifier))

def adjust(conn,body,role):
    old=batch(conn,routes.string(body,"batch"))
    version=routes.integer(body,"version",1)
    amount=routes.integer(body,"available",0,old["initial"])
    if version!=old["version"]:
        raise BusinessError("Batch version changed",code="batch_changed")
    if amount>old["available"]:
        raise BusinessError("Restock requires a fresh batch",422,code="invalid_adjustment")
    conn.execute(
        "INSERT INTO waste_entry(batch,version,removed,reason) VALUES (?,?,?,?)",
        (old["id"],version+1,old["available"]-amount,routes.string(body,"reason")),
    )
    conn.execute("UPDATE batch SET available=?,version=version+1 WHERE id=?",(amount,old["id"]))
    return dict(batch(conn,old["id"]))

def labels(conn,key):
    rows=conn.execute("SELECT label FROM dish_label WHERE dish=? ORDER BY label",(key,))
    return {row["label"] for row in rows}

def inventory(conn,body,role):
    dish=require(conn,routes.string(body,"dish"))
    results=conn.execute("SELECT * FROM batch WHERE dish=? ORDER BY expires,id",(dish["code"],))
    return {"dish":dict(dish),"labels":sorted(labels(conn,dish["code"])),
            "batches":[dict(row) for row in results]}

def disposal_report(conn,body,role):
    item=batch(conn,routes.string(body,"batch"))
    rows=conn.execute("SELECT version,removed,reason FROM waste_entry WHERE batch=? ORDER BY version",
                      (item["id"],))
    return {"batch":item["id"],"disposals":[dict(row) for row in rows]}


def window_report(conn,body,role):
    dish=require(conn,routes.string(body,"dish"))
    open_by=routes.integer(body,"ready_by")
    serve_at=routes.integer(body,"service_at",open_by)
    options=conn.execute(
        """
        SELECT id,ready,expires,available,version
        FROM batch
        WHERE dish=? AND ready<=? AND expires>? AND available>0
        ORDER BY expires,id
        """,
        (dish["code"],open_by,serve_at),
    )
    eligible=[dict(row) for row in options]
    return {"dish":dish["code"],"window":{"ready_by":open_by,"service_at":serve_at},
            "physical_portions":sum(row["available"] for row in eligible),"batches":eligible}

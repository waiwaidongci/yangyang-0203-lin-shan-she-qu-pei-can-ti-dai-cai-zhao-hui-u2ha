"""Keep ingredient declarations, diner restrictions, and sales stops independent."""
from domain import recipes,routes
from runtime.errors import BusinessError

def declaration(conn,dish):
    return conn.execute("SELECT * FROM declaration WHERE dish=? ORDER BY epoch DESC LIMIT 1",(dish,)).fetchone()

def advertise(conn,body,role):
    dish=recipes.require(conn,routes.string(body,"dish"))
    ingredients=recipes.tags(body,"allergens")
    expected=routes.integer(body,"expected")
    old=declaration(conn,dish["code"])
    actual=old["epoch"] if old else 0
    if actual!=expected:
        raise BusinessError("Recipe declaration changed",code="declaration_changed")
    verdict=routes.string(body,"quality")
    if verdict not in {"verified","inconclusive"}:
        raise BusinessError("Unknown declaration state",422,code="invalid_quality")
    current=actual+1
    conn.execute("INSERT INTO declaration VALUES (?,?,?,?,?)",
                 (dish["code"],current,routes.string(body,"laboratory"),verdict,routes.string(body,"proof")))
    conn.executemany("INSERT INTO ingredient VALUES (?,?,?)",
                     [(dish["code"],current,ingredient) for ingredient in ingredients])
    return status(conn,{"dish":dish["code"]},role)

def restrictions(conn,slot):
    return {row[0] for row in conn.execute("SELECT allergen FROM slot_allergen WHERE slot=?",(slot,))}

def revise_diet(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    if meal["version"]!=routes.integer(body,"version",1):
        raise BusinessError("Meal dietary constraints changed",code="slot_changed")
    markers=recipes.tags(body,"allergens")
    attestation=routes.string(body,"dietitian")
    conn.execute("DELETE FROM slot_allergen WHERE slot=?",(meal["code"],))
    conn.executemany("INSERT INTO slot_allergen VALUES (?,?)",[(meal["code"],item) for item in markers])
    conn.execute("UPDATE meal_slot SET version=version+1 WHERE code=?",(meal["code"],))
    conn.execute("INSERT INTO diet_revision VALUES (?,?,?)",(meal["code"],meal["version"]+1,attestation))
    return {"slot":meal["code"],"version":meal["version"]+1,"allergens":markers}

def ingredients_at(conn,dish,epoch):
    return {row[0] for row in conn.execute("SELECT allergen FROM ingredient WHERE dish=? AND epoch=?",
                                         (dish,epoch))}

def suspend(conn,body,role):
    item=recipes.batch(conn,routes.string(body,"batch"))
    reference=routes.string(body,"notice")
    reason=routes.string(body,"reason")
    conn.execute("INSERT INTO sales_stop VALUES (?,?,?)",(item["id"],reference,reason))
    return {"batch":item["id"],"notice":reference,"reason":reason}

def check(conn,meal,item,when):
    if conn.execute("SELECT 1 FROM sales_stop WHERE batch=?",(item["id"],)).fetchone():
        return "sales_stopped",None
    if item["ready"]>=meal["cutoff"]:
        return "not_ready_at_pack",None
    if item["expires"]<=meal["meal_at"]:
        return "expires_in_transit",None
    attested=declaration(conn,item["dish"])
    if not attested or attested["quality"]!="verified":
        return "missing_verified_declaration",None
    if restrictions(conn,meal["code"]) & ingredients_at(conn,item["dish"],attested["epoch"]):
        return "allergen_conflict",attested["epoch"]
    dish=recipes.require(conn,item["dish"])
    if dish["texture"]!=meal["texture"]:
        return "wrong_texture",attested["epoch"]
    if dish["transport"]!=routes.transport_for(conn,meal):
        return "wrong_temperature",attested["epoch"]
    return None,attested["epoch"]


class GateContext:
    """Policy tables preloaded once per recall so a full batch scan stays in-memory.

    The verdict order is identical to :func:`check`; callers can evaluate thousands
    of lots without issuing a handful of SQL queries per lot.
    """

    def __init__(self,conn,meal,dishes=()):
        self.stopped={row[0] for row in conn.execute("SELECT batch FROM sales_stop")}
        self.allergens=restrictions(conn,meal["code"])
        self.transport=routes.transport_for(conn,meal)
        codes=tuple(dict.fromkeys(code for code in dishes if code))
        if codes:
            marks=",".join("?" for _ in codes)
            self.dishes={row["code"]:row for row in conn.execute(
                f"SELECT * FROM dish WHERE code IN ({marks})",codes)}
        else:
            self.dishes={row["code"]:row for row in conn.execute("SELECT * FROM dish")}
        self.attested={}
        for row in conn.execute("SELECT * FROM declaration ORDER BY epoch DESC"):
            self.attested.setdefault(row["dish"],row)
        self.ingredients={}
        for row in conn.execute("SELECT dish,epoch,allergen FROM ingredient"):
            self.ingredients.setdefault((row["dish"],row["epoch"]),set()).add(row["allergen"])

    def check(self,meal,item):
        return evaluate(meal,item,self)


def evaluate(meal,item,ctx):
    if item["id"] in ctx.stopped:
        return "sales_stopped",None
    if item["ready"]>=meal["cutoff"]:
        return "not_ready_at_pack",None
    if item["expires"]<=meal["meal_at"]:
        return "expires_in_transit",None
    attested=ctx.attested.get(item["dish"])
    if not attested or attested["quality"]!="verified":
        return "missing_verified_declaration",None
    epoch=attested["epoch"]
    if ctx.allergens & ctx.ingredients.get((item["dish"],epoch),frozenset()):
        return "allergen_conflict",epoch
    dish=ctx.dishes.get(item["dish"])
    if dish is None or dish["texture"]!=meal["texture"]:
        return "wrong_texture",epoch
    if dish["transport"]!=ctx.transport:
        return "wrong_temperature",epoch
    return None,epoch

def status(conn,body,role):
    dish=recipes.require(conn,routes.string(body,"dish"))
    current=declaration(conn,dish["code"])
    if not current:
        return {"dish":dish["code"],"quality":"unverified","allergens":[]}
    return {**dict(current),"allergens":sorted(ingredients_at(conn,dish["code"],current["epoch"]))}

def attached_diet(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    recent=conn.execute(
        "SELECT dietitian,version FROM diet_revision WHERE slot=? ORDER BY version DESC LIMIT 1",
        (meal["code"],),
    ).fetchone()
    return {"slot":meal["code"],"version":meal["version"],"allergens":sorted(restrictions(conn,meal["code"])),
            "attestation":dict(recent) if recent else None}


def check_batch_for_slot(conn,body,role):
    meal=routes.slot(conn,routes.string(body,"slot"))
    lot=recipes.batch(conn,routes.string(body,"batch"))
    now=routes.integer(body,"at")
    routes.check_clock(meal,now)
    problem,epoch=check(conn,meal,lot,now)
    return {"slot":meal["code"],"batch":lot["id"],"slot_version":meal["version"],
            "declaration":epoch,"blocked_by":problem,"eligible":problem is None}


def stop_order(conn,body,role):
    lot=recipes.batch(conn,routes.string(body,"batch"))
    item=conn.execute("SELECT notice,reason FROM sales_stop WHERE batch=?",(lot["id"],)).fetchone()
    return {"batch":lot["id"],"stop":dict(item) if item else None}
